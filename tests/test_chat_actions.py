"""Regressions from real chats: claimed actions, wrong weekdays, a search query as the
answer, slow and wrong mail answers, web searches about Amrit's own cards."""

import asyncio
import json
from datetime import date, datetime

import pytest

import amrit.agent as agent_mod
from amrit import chat_actions, config, jobs, recipes, toolroute
from amrit.actions import find_date
from amrit.agent import Agent, mail_account
from amrit.connectors import google as gg
from amrit.daemon import Daemon
from amrit.keys import KeyStore
from amrit.llm import CallStats
from tests.fakes import DictBackend, FakeLocal

TODAY = date(2026, 12, 24)   # a Thursday
CLASSIFY = "command\nto do ONE of these actions"


class Model:
    """Cloud model that picks its answer by the system prompt, and keeps the prompts."""
    provider = "groq"
    model = "fake"

    def __init__(self, answers):
        self.answers, self.prompts = answers, []
        self.last_stats = CallStats("groq", "fake", 1, 1, 0.01)

    async def stream(self, messages, api_key):
        system = messages[0]["content"]
        self.prompts.append(system)
        for key, ans in self.answers.items():
            if key in system:
                yield ans
                return
        yield "ok"


class Local(FakeLocal):
    def __init__(self):
        super().__init__()
        self.prompts = []

    async def stream(self, messages):
        self.prompts.append(messages)
        yield "Two hackathon notices."


def make(answers=None):
    config.ensure_home()
    ks = KeyStore(config.db_path(), DictBackend())
    ks.add("groq", "g1", "s1")
    ks.add("tavily", "t1", "s2")
    model, local = Model(answers or {}), Local()
    d = Daemon(config.load(), clients={"groq": model, "groq-fast": model, "ollama": local}, keys=ks)
    return d, model, local


def say(d, text, trigger="you", history=()):
    out = []

    async def send(m):
        out.append(m)

    asyncio.run(d.agent.chat([*history, {"role": "user", "content": text}], trigger, send))
    return out


def tools(out):
    return [m["event"]["data"].get("tool") for m in out
            if m["type"] == "event" and m["event"]["type"] == "tool_call"]


def classify(action, **args):
    return {CLASSIFY: json.dumps({"action": action, "args": args})}


def saved_recipe():
    return recipes.save("what is on my day", name="day-check", title="Day Check")


@pytest.fixture(autouse=True)
def no_web(monkeypatch):
    calls = []
    monkeypatch.setattr(agent_mod, "web_search",
                        lambda keys, q, n=8: calls.append(q) or
                        [{"title": "Agents", "url": "https://a.example/x", "snippet": "news"}])
    return calls


# ---- 1. actions -------------------------------------------------------------

def test_focus_mode_really_starts_and_the_model_is_told():
    d, model, _ = make(classify("timer_start", minutes=25, focus=True))
    started = []
    d.start_timer = lambda *a, **k: started.append(a) or {"label": "Focus"}
    out = say(d, "turn on focus mode for 50 minutes")
    assert started == [(50, "Focus", True)]   # the typed number beats the model's
    assert "amrit.action timer_start" in tools(out)
    assert "<action_result>\nDONE: Focus mode started for 50 minutes" in model.prompts[-1]
    assert out[-1]["type"] == "done" and out[-1]["action"]
    d.log.close()


def test_no_action_without_one_and_the_prompt_forbids_claiming():
    d, model, _ = make(classify("none"))
    out = say(d, "turn on the radio")
    assert not [t for t in tools(out) if str(t).startswith("amrit.action")]
    assert "Never say you started" in model.prompts[-1]
    assert "<action_result>\n" not in model.prompts[-1]
    d.log.close()


def test_recipes_and_jobs_cannot_trigger_actions():
    d, model, _ = make(classify("timer_start", minutes=5))
    for trigger in ("recipe", "job"):
        say(d, "start focus mode", trigger=trigger)
    assert d.timer is None and not any(CLASSIFY in p for p in model.prompts)
    d.log.close()


def test_schedule_a_recipe_makes_a_job_not_a_calendar_card():
    saved_recipe()
    d, model, _ = make(classify("job_add", schedule="daily 09:00", recipe="day-check"))
    say(d, "schedule my day-check recipe every weekday at 8am")
    assert [(j["recipe"], j["schedule"]) for j in jobs.list_all()] == [("day-check", "weekdays 08:00")]
    assert d.approvals.list() == []
    d.log.close()
    jobs.delete(1)
    d, model, _ = make()   # even when the quick model says "none": no calendar card
    say(d, "schedule my day-check recipe every weekday at 8am")
    assert d.approvals.list() == []
    assert not any("Turn the user's request into ONE" in p for p in model.prompts)
    d.log.close()


def test_job_pause_resume_delete_and_local_only():
    saved_recipe()
    jobs.add("daily 08:00", recipe="day-check")
    for action, text, paused in (("job_pause", "pause job 1", True),
                                 ("job_resume", "resume job 1", False)):
        d, _, _ = make(classify(action, job=1))
        say(d, text)
        assert jobs.get(1)["paused"] is paused
        d.log.close()
    d, _, _ = make(classify("job_delete", job="day-check"))
    say(d, "delete the day-check job", trigger="app")   # the phone app can't do that
    assert jobs.get(1)
    say(d, "delete the day-check job")
    assert jobs.list_all() == []
    d.log.close()
    d, _, _ = make(classify("local_only", on=True))
    say(d, "turn on local only mode")
    assert d.router.privacy
    d.router.set_privacy(False)
    d.log.close()


def test_run_recipe_answers_with_the_recipe():
    saved_recipe()
    d, model, _ = make(classify("recipe_run", name="day-check"))
    out = say(d, "run my day-check recipe")
    assert out[-1]["type"] == "done" and out[-1]["action"]
    assert recipes.get("day-check")["runs"] == 1
    d.log.close()


def test_card_yes_goes_through_decide():
    d, model, _ = make(classify("card_answer", card="1", yes=False))
    cid = d.approvals.add("hackathon", "XYZ Hack", {}, "k1")
    say(d, f"say no to card {cid}")
    assert d.approvals.get(cid)["status"] == "rejected"
    assert d.approvals.get(cid)["decided_by"] == "you"
    d.log.close()


def test_two_matching_cards_are_listed_not_answered(no_web):
    d, model, _ = make(classify("card_answer", card="BUILD&BREAK hackathon", yes=True))
    a = d.approvals.add("hackathon", "BUILD&BREAK || E-Summit '27", {}, "k1")
    b = d.approvals.add("hackathon", "BUILD&BREAK", {}, "k2")
    say(d, "mark the BUILD&BREAK hackathon card as yes")
    assert {d.approvals.get(a)["status"], d.approvals.get(b)["status"]} == {"pending"}
    assert f"#{a} " in model.prompts[-1] and f"#{b} " in model.prompts[-1]
    assert "NOT DONE" in model.prompts[-1] and no_web == []
    d.log.close()


def test_validate_is_strict():
    v = chat_actions.validate
    assert v({"action": "rm_rf", "args": {}}, "x") is None
    assert v({"action": "deck", "args": {"key": "sleep"}}, "sleep") is None
    assert v({"action": "card_answer", "args": {"card": 3, "yes": True}}, "say no to card 3") is None
    assert v({"action": "card_answer", "args": {"card": 3, "yes": True}}, "card 3") is None
    assert not chat_actions.looks_like_action("don't approve card 3")
    assert not chat_actions.looks_like_action("how do I start focus mode?")
    assert not chat_actions.looks_like_action("remind me to pause the job hunt")
    for s in ("next track", "lock my laptop", "please approve card 4", "add a job to run x daily"):
        assert chat_actions.looks_like_action(s), s


# ---- 2. dates ---------------------------------------------------------------

@pytest.mark.parametrize("text,want", [
    ("on friday at 5pm", "2026-12-25"), ("today", "2026-12-24"), ("tomorrow", "2026-12-25"),
    ("the day after tomorrow", "2026-12-26"), ("next thursday", "2026-12-31"),
    ("this thursday", "2026-12-24"), ("in 3 days", "2026-12-27"), ("in 2 weeks", "2027-01-07"),
    ("on 25 dec", "2026-12-25"), ("by Dec 25th", "2026-12-25"), ("on 5/1", "2027-01-05"),
    ("next mon", "2026-12-28"), ("I sat down with the sun", None), ("31/2", None)])
def test_find_date(text, want):
    assert find_date(text, TODAY) == want


def test_reminder_card_gets_the_right_friday():
    wrong = json.dumps({"kind": "event", "summary": "Submit DBMS assignment",
                        "start": "2026-12-30T17:00:00", "end": None})
    d, model, _ = make({"Turn the user's request into ONE": wrong})
    d.agent.now = lambda: datetime(2026, 12, 24, 10, 0)
    say(d, "remind me to submit the DBMS assignment on friday at 5pm")
    assert d.approvals.list()[0]["payload"]["start"] == "2026-12-25T17:00:00"
    assert "Friday 2026-12-25" in model.prompts[-1]
    d.log.close()


# ---- 3. web -----------------------------------------------------------------

def test_a_search_query_is_never_the_answer():
    d, model, _ = make({"Web search results": "web: latest AI agent news week of Dec 24 2026"})
    out = say(d, "latest news about AI agents this week")
    say(d, "explain binary search")   # no search: no "summarize the results" line
    assert "summarizing those web results" not in model.prompts[-1]
    assert "https://a.example/x" in out[-1]["text"] and not out[-1]["text"].startswith("web:")
    assert not any(m.get("text", "").startswith("web:") for m in out if m["type"] == "chunk")
    d.log.close()


def test_empty_search_says_so(monkeypatch):
    monkeypatch.setattr(agent_mod, "web_search", lambda *a: [])
    d, _, _ = make()
    assert "came back empty" in say(d, "latest news about AI agents")[-1]["text"]
    d.log.close()


# ---- 4. mail ----------------------------------------------------------------

def test_college_mail_list_is_built_from_the_mail(monkeypatch, no_web):
    monkeypatch.setattr(gg, "accounts", lambda: [{"label": "main", "email": "a@gmail.com"},
                                                  {"label": "hack", "email": "a@college.in"}])
    assert mail_account("my college mail") == mail_account("the hack mail") == "hack"
    assert mail_account("any hackathon mails") is None
    d, model, local = make()
    seen = {}

    async def mail(query=None, n=10, emit=None, force=False, account=None):
        seen.update(query=query, account=account)
        return [{"from": "Dean <dean@college.in>", "subject": "Hackathon on Friday",
                 "snippet": "register", "t": 1798000000, "account": "hack"},
                {"from": "Shop", "subject": "Sale", "snippet": "buy", "t": 1798000000,
                 "account": "hack"}]

    d.hub.mail = mail
    out = say(d, "any hackathon emails in my college mail this week?")
    assert seen == {"query": "newer_than:7d hackathon", "account": "hack"}
    text = out[-1]["text"]
    assert "Hackathon on Friday" in text and "Sale" not in text and "In short:" in text
    assert out[-1]["private"] and no_web == [] and model.prompts == [] and len(local.prompts) == 1
    d.log.close()


def test_mail_in_the_answer_means_no_web_search(no_web):
    d, _, local = make()

    async def mail(*a, **k):
        return [{"from": "X", "subject": "Hackathon", "snippet": "s", "unread": True}]

    d.hub.mail = mail
    say(d, "summarize the latest hackathon email")
    assert no_web == []
    assert '<data source="gmail">' in local.prompts[0][0]["content"]
    assert "never say you cannot access" in local.prompts[0][0]["content"]
    d.log.close()


# ---- 5. needless searches ----------------------------------------------------

@pytest.mark.parametrize("text", [
    "mark the BUILD&BREAK hackathon card as yes", "what hackathon cards are in my inbox",
    "do my recipes include hackathons", "what's the latest in my inbox"])
def test_own_things_are_not_searched(text):
    pick = toolroute.choose(text, privacy=False, private_ctx=False, can_search=True)
    assert pick.tool != "web"


def test_real_web_questions_still_search():
    for text in ("latest graphics card prices", "weather today", "web: my inbox zero tips"):
        assert toolroute.choose(text, privacy=False, private_ctx=False, can_search=True).tool == "web"


def test_voice_cannot_answer_cards():
    import asyncio
    from amrit import chat_actions

    res = asyncio.run(chat_actions.execute(object(), "card_answer", {"id": 1, "yes": True}, "voice"))
    assert res["ok"] is False and "voice" in str(res).lower()
