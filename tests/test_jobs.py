"""Recurring jobs: schedules, due runs, delivery, CLI, phone. No network."""

import ast
import asyncio
import json
import re
from datetime import datetime
from pathlib import Path

import pytest

from amrit import cli, config, jobs, notify, recipes, telegram
from amrit.humanize import humanize
from tests.test_recipes import FAKE_KEY, with_daemon
from tests.test_telegram import message
from tests.test_telegram import run as phone_run

ROOT = Path(__file__).resolve().parent.parent


def at(day, hour=0, minute=0):
    return datetime(2026, 12, day, hour, minute)   # 21 December 2026 is a Monday


def ts(day, hour=0, minute=0):
    return at(day, hour, minute).timestamp()


def answer(d, text="the answer", seen=None, **flags):
    async def chat(messages, trigger, send, task="chat"):
        if seen is not None:
            seen.append((messages[-1]["content"], trigger))
        await send({"type": "done", "run_id": 1, "text": text, **flags})

    d.agent.chat = chat


def pushes(monkeypatch, d):
    sent = []
    d.cfg.ntfy_topic = "made-up-topic"
    monkeypatch.setattr(notify, "send_ntfy",
                        lambda server, topic, msg, **kw: sent.append((kw["title"], msg)))
    return sent


# ---- schedules ---------------------------------------------------------------

def test_next_run():
    assert jobs.next_run("daily 08:00", at(21, 7, 59)) == at(21, 8)
    assert jobs.next_run("daily 08:00", at(21, 8)) == at(22, 8)           # strictly after
    assert jobs.next_run("weekdays 08:00", at(25, 9)) == at(28, 8)        # Fri -> Mon
    assert jobs.next_run("weekends 10:30", at(21, 0)) == at(26, 10, 30)
    assert jobs.next_run("weekends 10:30", at(27, 11)) == datetime(2027, 1, 2, 10, 30)
    assert jobs.next_run("mon,wed,fri 18:00", at(23, 18)) == at(25, 18)
    assert jobs.next_run("mon 00:00", at(21, 0, 0)) == at(28)
    assert jobs.next_run("every 30m", at(31, 23, 45)) == datetime(2027, 1, 1, 0, 15)
    assert jobs.next_run("every 2h", at(21, 1, 7)) == at(21, 3, 7)


def test_normalize_and_describe():
    assert jobs.normalize(" Weekdays  8:00 ") == "weekdays 08:00"
    assert jobs.normalize("fri,mon,wed 18:00") == "mon,wed,fri 18:00"
    assert jobs.normalize("mon,tue,wed,thu,fri 07:00") == "weekdays 07:00"
    assert jobs.normalize("every 120m") == "every 2h"
    assert jobs.describe("weekdays 08:00") == "every weekday at 8:00"
    assert jobs.describe("daily 23:05") == "every day at 23:05"
    assert jobs.describe("mon,wed,fri 18:00") == "every Mon, Wed and Fri at 18:00"
    assert jobs.describe("sun 09:00") == "every Sun at 9:00"
    assert jobs.describe("every 1h") == "every hour"
    assert jobs.describe("every 90m") == "every 90 minutes"


@pytest.mark.parametrize("bad", [
    "", "daily", "08:00", "daily 24:00", "daily 8:60", "daily 8", "funday 08:00", "mon, fri 08:00",
    "every 14m", "every 0h", "every 2d", "every 999h", "every -30m", "daily 08:00 now"])
def test_bad_schedules(bad):
    with pytest.raises(ValueError) as e:
        jobs.parse(bad)
    assert len(str(e.value)) > 15


# ---- store and due runs --------------------------------------------------------

def test_store():
    rec = recipes.save("calendar tasks week ahead")
    a = jobs.add("daily 08:00", recipe=rec["name"], now=ts(21, 7))
    assert a["title"] == rec["title"] and a["next_run"] == ts(21, 8)
    b = jobs.add("every 30m", prompt=f"use {FAKE_KEY} to list repos", now=ts(21, 7))
    assert FAKE_KEY not in jobs.path().read_text(encoding="utf-8")
    for kwargs in ({}, {"recipe": "nope"}, {"recipe": rec["name"], "prompt": "x"},
                   {"prompt": "y" * 1001}):
        with pytest.raises(ValueError):
            jobs.add("daily 08:00", **kwargs)
    assert jobs.delete(b["id"]) and not jobs.delete(b["id"])
    assert jobs.add("daily 08:00", prompt="hello there")["id"] == b["id"] + 1   # not reused
    for _ in range(jobs.MAX_JOBS - 2):
        jobs.add("daily 08:00", prompt="hello there")
    with pytest.raises(ValueError):
        jobs.add("daily 08:00", prompt="hello there")


def test_claim_due_once_and_catch_up():
    j = jobs.add("daily 08:00", prompt="hello there", now=ts(21, 7))["id"]
    assert jobs.claim_due(2, ts(21, 7, 59)) == []
    assert jobs.claim_due(2, ts(21, 8, 0)) == [j]
    assert jobs.claim_due(2, ts(21, 8, 0)) == []                      # same slot: never twice
    assert jobs.get(j)["next_run"] == ts(22, 8)
    assert jobs.claim_due(2, ts(22, 9, 59)) == [j]                    # woke within 2 hours
    assert jobs.claim_due(2, ts(23, 10, 1)) == []                     # too old: skipped
    assert jobs.get(j)["next_run"] == ts(24, 8)
    assert jobs.claim_due(2, ts(28, 8, 30)) == [j]                    # days off: once, latest slot
    assert jobs.get(j)["next_run"] == ts(29, 8)
    assert jobs.claim_due(0, ts(29, 8, 1)) == [j]                     # on time even with 0
    assert jobs.claim_due(0, ts(30, 8, 30)) == []


def test_claim_every_and_pause():
    j = jobs.add("every 30m", prompt="hello there", now=ts(21, 8))["id"]
    assert jobs.claim_due(2, ts(21, 11, 10)) == [j]                   # once, not six times
    assert jobs.get(j)["next_run"] == ts(21, 11, 30)
    jobs.set_paused(j, True)
    assert jobs.claim_due(2, ts(21, 12)) == []
    jobs.set_paused(j, False, now=ts(21, 15))
    assert jobs.get(j)["next_run"] == ts(21, 15, 30)


# ---- daemon: running and delivery ------------------------------------------------

def test_due_run_delivers_over_ntfy(monkeypatch):
    async def fn(d):
        seen, sent = [], pushes(monkeypatch, d)
        answer(d, "**bold** " + "x" * 500, seen)
        rec = recipes.save("calendar tasks week ahead")
        job = jobs.add("daily 08:00", recipe=rec["name"], title="Week", now=ts(21, 7))
        await d.run_due_jobs(ts(21, 8))
        await d.run_due_jobs(ts(21, 8))
        assert seen == [(rec["prompt"], "job")]
        ((title, body),) = sent
        assert title == "⏰ Week" and body.startswith("bold x") and len(body) == 300
        assert jobs.get(job["id"])["last_ok"] is True and recipes.get(rec["name"])["runs"] == 1
        ev = next(e for e in d.log.query(limit=50) if e["summary"] == 'job "Week"')
        assert ev["trigger"] == "job" and humanize(ev) == "Job: Week"

    with_daemon(fn)


@pytest.mark.parametrize("flag", ["private", "sensitive"])
def test_private_answer_not_sent(monkeypatch, flag):
    async def fn(d):
        sent = pushes(monkeypatch, d)
        answer(d, "secret mail text", **{flag: True})
        job = jobs.add("daily 08:00", prompt="read my mail")
        assert await d.run_job(job["id"])
        assert sent == [(f"⏰ {job['title']}", telegram.PRIVATE_NOTICE)]

    with_daemon(fn)


def test_nothing_sent_in_local_only_or_focus(monkeypatch):
    async def fn(d):
        sent = pushes(monkeypatch, d)
        answer(d)
        job = jobs.add("daily 08:00", prompt="hello there")["id"]
        d.router.set_privacy(True)
        assert await d.run_job(job)
        d.router.set_privacy(False)
        d.start_timer(25, "Focus", True)
        assert await d.run_job(job)
        d._end_timer(completed=False)
        assert sent == [] and jobs.get(job)["last_ok"] is True

    with_daemon(fn)


def test_failures_are_recorded(monkeypatch):
    async def fn(d):
        sent = pushes(monkeypatch, d)
        rec = recipes.save("calendar tasks week ahead")
        job = jobs.add("daily 08:00", recipe=rec["name"])["id"]
        recipes.delete(rec["name"])
        assert not await d.run_job(job)
        assert jobs.get(job)["last_ok"] is False and sent == []

        answer(d)
        other = jobs.add("daily 08:00", prompt="hello there")["id"]
        monkeypatch.setattr(notify, "send_ntfy", lambda *a, **k: 1 / 0)
        assert not await d.run_job(other)
        assert jobs.get(other)["last_ok"] is False

    with_daemon(fn)


def test_jobs_never_overlap():
    async def fn(d):
        running, most = [], []

        async def chat(messages, trigger, send, task="chat"):
            running.append(1)
            most.append(len(running))
            await asyncio.sleep(0.02)
            running.pop()
            await send({"type": "done", "run_id": 1, "text": "ok"})

        d.agent.chat = chat
        a = jobs.add("daily 08:00", prompt="first thing")["id"]
        b = jobs.add("daily 08:00", prompt="second thing")["id"]
        assert await asyncio.gather(d.run_job(a), d.run_job(b), d.run_job(a)) == [True, True, False]
        assert most == [1, 1]

    with_daemon(fn)


def test_telegram_preferred(monkeypatch):
    async def fn(d, tg, api):
        sent = pushes(monkeypatch, d)
        answer(d, "**hello**")
        job = jobs.add("daily 08:00", prompt="say hello", title="Hi")["id"]
        assert await d.run_job(job)
        assert api.texts() == ["⏰ Hi\n\nhello"] and sent == []
        answer(d, "secret", private=True)
        await d.run_job(job)
        assert api.texts()[-1] == "⏰ Hi\n\n" + telegram.PRIVATE_NOTICE
        api.fail = True
        assert not await d.run_job(job) and sent == []

    phone_run(fn)


def test_phone_commands():
    async def fn(d, tg, api):
        await tg.handle(message("/every weekdays 08:00 nope"))
        assert "no recipe named 'nope'" in api.texts()[-1] and jobs.list_all() == []
        recipes.save("calendar tasks week ahead", name="morning-check")
        await tg.handle(message("/every weekdays 08:00 morning-check"))
        (job,) = jobs.list_all()
        assert job["recipe"] == "morning-check" and job["schedule"] == "weekdays 08:00"
        await tg.handle(message("/every 30m morning-check"))
        assert jobs.list_all()[-1]["schedule"] == "every 30m"
        await tg.handle(message(f"/pause {job['id']}"))
        assert jobs.get(job["id"])["paused"]
        await tg.handle(message("/jobs"))
        assert "every weekday at 8:00, paused" in api.texts()[-1]
        await tg.handle(message(f"/resume {job['id']}"))
        assert not jobs.get(job["id"])["paused"]
        await tg.handle(message("/pause 99"))
        assert api.texts()[-1].startswith("Use /pause")

    phone_run(fn)


# ---- CLI, config, lists ----------------------------------------------------------

def test_cli_add_list_run_rm(capsys):
    async def fn(d):
        answer(d)

        async def run(*args):
            return await asyncio.to_thread(cli.main, ["job", *args])

        assert await run() == 0
        assert "No jobs yet" in capsys.readouterr().out
        assert await run("add", "weekdays 08:00", "--prompt", "say hello", "--title", "Hi") == 0
        assert await run("add", "sometimes", "--prompt", "say hello") == 1
        capsys.readouterr()
        assert await run("list") == 0
        assert "every weekday at 8:00" in capsys.readouterr().out
        assert await run("pause", "1") == 0 and jobs.get(1)["paused"]
        assert await run("run", "1") == 0 and jobs.get(1)["last_ok"] is True
        assert await run("resume", "1") == 0
        assert await run("rm", "1") == 0 and jobs.list_all() == []
        assert await run("rm", "1") == 1

    with_daemon(fn)


def test_config_section():
    cfg = config.load()
    assert cfg.jobs_enabled and cfg.jobs_catch_up_hours == 2
    text = config.config_path().read_text(encoding="utf-8")
    config.config_path().write_text(text.split("[jobs]")[0], encoding="utf-8")
    config.load()
    assert "[jobs]" in config.config_path().read_text(encoding="utf-8")


def test_allowed_lists_match():
    py = (ROOT / "amrit" / "robot" / "panel.py").read_text(encoding="utf-8")
    rs = (ROOT / "desktop" / "src" / "main.rs").read_text(encoding="utf-8")
    qt = ast.literal_eval(re.search(r"^ALLOWED = (\{.*?\})", py, re.M | re.S).group(1))
    block = re.search(r"const ALLOWED: &\[&str\] = &\[(.*?)\];", rs, re.S).group(1)
    tauri = set(re.findall(r'"([a-z_]+)"', block))
    assert qt == tauri
    assert {"job_list", "job_pause", "job_resume", "job_delete", "job_run"} <= qt
    assert "job_add" not in qt
    assert {f"skill_{n}" for n in ("list", "add", "update", "delete", "log", "unlog", "plan",
                                   "milestone", "resource")} <= qt
