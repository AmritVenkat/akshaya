"""Saved recipes: store, offers, cards, running, CLI and phone. No network."""

import asyncio
import json

from amrit import cli, client, config, recipes, telegram
from tests.test_daemon import run_with_daemon
from tests.test_telegram import message
from tests.test_telegram import run as phone_run

FAKE_KEY = "gsk_" + "a1B2" * 8   # made up
TOOLS = ("calendar", "tasks")


def fake_chat(d, tools=TOOLS, **flags):
    async def chat(messages, trigger, send, task="chat"):
        for tool in tools:
            ev = d.log.emit("tool_call", tool, trigger=trigger, tool=tool)
            await send({"type": "event", "event": ev})
        await send({"type": "done", "run_id": 1, "text": "answer", **flags})

    d.agent.chat = chat


def cards(d):
    return [c for c in d.approvals.list(None) if c["kind"] == "save_recipe"]


def with_daemon(fn):
    from amrit.daemon import Daemon
    from amrit.keys import KeyStore
    from tests.fakes import DictBackend
    from tests.test_daemon import FakeModel

    async def main():
        config.ensure_home()
        d = Daemon(config.load(), clients={"ollama": FakeModel()},
                   keys=KeyStore(config.db_path(), DictBackend()))
        await d.start()
        try:
            await fn(d)
        finally:
            await d.close()

    asyncio.run(main())


async def ask(text):
    return [m async for m in client.stream("chat", {"messages": [{"role": "user", "content": text}]})]


def later(monkeypatch, seconds=recipes.OFFER_EVERY_S + 1):
    now = recipes.time.time() + seconds
    monkeypatch.setattr(recipes.time, "time", lambda: now)


def test_suggest_slug_and_dedupe():
    s = recipes.suggest("Can you please show me my calendar and tasks for the week ahead", ["b", "a", "a"])
    assert s["title"] == "Calendar Tasks Week Ahead" and s["name"] == "calendar-tasks-week-ahead"
    assert s["tools"] == ["a", "b"]
    assert recipes.slugify("  Héllo, World!! ") == "h-llo-world" and recipes.slugify("???") == "recipe"
    assert recipes.save("calendar tasks week ahead")["name"] == "calendar-tasks-week-ahead"
    assert recipes.save("Calendar, tasks: week ahead!")["name"] == "calendar-tasks-week-ahead-2"
    assert recipes.suggest("calendar tasks week ahead?", [])["name"] == "calendar-tasks-week-ahead-3"
    assert recipes.save("x " * 3, name="My Name")["name"] == "my-name"


def test_store_cap_length_and_redaction():
    import pytest

    rec = recipes.save(f"use {FAKE_KEY} to list my repos")
    text = recipes.path().read_text(encoding="utf-8")
    assert FAKE_KEY not in text and FAKE_KEY not in json.dumps(rec) and "[REDACTED" in rec["prompt"]
    assert "redacted" not in rec["name"]
    with pytest.raises(ValueError):
        recipes.save("y" * (recipes.MAX_PROMPT + 1))
    for i in range(recipes.MAX_RECIPES - 1):
        recipes.save(f"prompt number {i}")
    with pytest.raises(ValueError):
        recipes.save("one too many")
    assert len(recipes.list_all()) == recipes.MAX_RECIPES
    assert recipes.delete(rec["name"]) and not recipes.delete(rec["name"])


def test_offer_after_multi_tool_turn_then_yes_saves():
    async def fn(d):
        fake_chat(d)
        msgs = await ask("my calendar and tasks")
        assert msgs[-1]["type"] == "done"
        assert msgs[-2]["event"]["type"] == "approval_requested"
        (card,) = cards(d)
        assert card["payload"]["name"] == "calendar-tasks"
        assert card["payload"]["tools"] == sorted(TOOLS) and recipes.list_all() == []
        res = await d.decide(card["id"], True, "phone")
        assert res["status"] == "done", res
        assert recipes.get("calendar-tasks")["prompt"] == "my calendar and tasks"

    with_daemon(fn)


def test_not_offered(monkeypatch):
    async def fn(d):
        for tools, flags in ((TOOLS, {"private": True}), (TOOLS, {"sensitive": True}),
                             (("calendar", "calendar"), {})):
            fake_chat(d, tools, **flags)
            await ask("my calendar and tasks")
        assert cards(d) == []

        fake_chat(d)
        d.cfg.recipes_offer = False
        await ask("my calendar and tasks")
        assert cards(d) == []
        d.cfg.recipes_offer = True
        await ask("good morning")          # too short to be a recipe
        assert cards(d) == []

        await ask("the first thing")
        await ask("the second thing")          # within 10 minutes
        (card,) = cards(d)
        later(monkeypatch)
        await ask("the first thing")           # its card is still waiting
        assert len(cards(d)) == 1
        await d.decide(card["id"], False, "you")
        later(monkeypatch, 3 * recipes.OFFER_EVERY_S)
        await ask("the first  THING")          # you said no
        assert len(cards(d)) == 1
        recipes.save("the third thing")
        await ask("the third thing")           # already a recipe
        assert len(cards(d)) == 1
        await ask("the second thing")
        assert len(cards(d)) == 2

    with_daemon(fn)


def test_recipe_run_streams_and_records():
    async def fn():
        await client.call("recipe_add", {"prompt": "hi there friend", "name": "hi"})
        msgs = [m async for m in client.stream("recipe_run", {"name": "hi"})]
        assert msgs[-1]["type"] == "done" and msgs[-1]["text"] == "hello there"
        first = msgs[0]["event"]
        assert first["summary"] == 'recipe "Hi Friend"' and first["trigger"] == "recipe"
        assert first["data"]["conversation"] == "recipe:hi"
        from amrit.humanize import humanize

        assert humanize(first) == "Running recipe: Hi Friend"
        assert recipes.get("hi")["runs"] == 1 and recipes.get("hi")["last_run"]
        assert (await client.call("inbox"))["cards"] == []
        bad = [m async for m in client.stream("recipe_run", {"name": "nope"})]
        assert bad[-1]["type"] == "error"

    run_with_daemon(fn)


def test_cli_add_list_run_rm(capsys):
    async def fn():
        async def run(*argv):
            code = await asyncio.to_thread(cli.main, ["recipe", *argv])
            return code, capsys.readouterr()

        assert (await run("add", "say hi to me", "--name", "greet"))[0] == 0
        code, out = await run("list")
        assert code == 0 and "greet" in out.out and "Say Hi" in out.out
        code, out = await run("run", "greet")
        assert code == 0 and "hello there" in out.out
        assert (await run("rm", "greet"))[0] == 0 and recipes.list_all() == []
        assert (await run("rm", "greet"))[0] == 1

    run_with_daemon(fn)


def test_phone_recipes_and_run():
    async def fn(d, tg, api):
        await tg.handle(message("/recipes"))
        recipes.save("hi", name="greet")
        recipes.save("local: what is in my notes", name="secret")
        for i in range(20):
            recipes.save(f"filler {i}")
        await tg.handle(message("/recipes"))
        await tg.handle(message("/run greet"))
        await tg.handle(message("/run secret"))
        await tg.handle(message("/run nothing"))
        got = api.texts()
        assert got[0] == "No recipes saved yet."
        assert got[1].startswith("greet  Hi") and got[1].count("\n") == 15   # 15 + "more"
        assert got[2] == "hello there"
        assert got[3] == telegram.PRIVATE_NOTICE
        assert got[4].startswith("Use /run")
        assert tg.history == [] and recipes.get("secret")["runs"] == 1

    phone_run(fn)


def test_phone_chat_offers_card():
    async def fn(d, tg, api):
        fake_chat(d)
        await tg.handle(message("my calendar and tasks"))
        for _ in range(100):
            if len(api.of("sendMessage")) > 1:
                break
            await asyncio.sleep(0.01)
        sent = api.of("sendMessage")
        assert sent[0]["text"] == "answer" and "Save recipe" in sent[1]["text"]
        assert sent[1]["reply_markup"]

    phone_run(fn)
