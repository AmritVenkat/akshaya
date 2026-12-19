import asyncio
import json
import time

import httpx
import pytest

from akshaya import config
from akshaya.agent import Agent
from akshaya.connectors import github as gh
from akshaya.connectors import google as gg
from akshaya.connectors import leetcode as lc
from akshaya.events import EventLog
from akshaya.hub import ConnectorError, Hub, brief_text
from akshaya.keys import KeyStore
from akshaya.router import Router
from tests.fakes import DictBackend, FakeLocal, ScriptedCloud

DAY = 86400


# ---- LeetCode ----------------------------------------------------------------

def _profile_payload():
    today = int(time.time()) // DAY * DAY
    return {
        "matchedUser": {
            "username": "u", "profile": {"ranking": 1234},
            "submitStats": {"acSubmissionNum": [{"difficulty": "All", "count": 10},
                                                {"difficulty": "Easy", "count": 7}]},
            "tagProblemCounts": {
                "fundamental": [{"tagName": "Array", "tagSlug": "array", "problemsSolved": 9}],
                "intermediate": [{"tagName": "Hash Table", "tagSlug": "hash-table",
                                  "problemsSolved": 5}],
                "advanced": [{"tagName": "Dynamic Programming", "tagSlug": "dynamic-programming",
                              "problemsSolved": 1}],
            },
            "userCalendar": {"streak": 3, "totalActiveDays": 20,
                             "submissionCalendar": json.dumps({str(today): 2})},
        },
        "recentAcSubmissionList": [{"title": "Two Sum", "titleSlug": "two-sum",
                                    "timestamp": str(int(time.time()) - 3600)}],
    }


def test_leetcode_profile_and_suggest(monkeypatch):
    def fake_post(query, variables):
        if "matchedUser" in query:
            return _profile_payload()
        return {"questionList": {"totalNum": 3, "data": [
            {"title": "Paid", "titleSlug": "paid", "difficulty": "Medium", "acRate": 90,
             "isPaidOnly": True},
            {"title": "Two Sum", "titleSlug": "two-sum", "difficulty": "Medium", "acRate": 80,
             "isPaidOnly": False},
            {"title": "Free One", "titleSlug": "free-one", "difficulty": "Medium", "acRate": 70,
             "isPaidOnly": False},
        ]}}

    monkeypatch.setattr(lc, "_post", fake_post)
    p = lc.profile("u")
    assert p["streak"] == 3 and p["submitted_today"] == 2
    assert p["weak_topics"][0]["solved"] == 0  # untouched core topic is weakest
    pick = lc.suggest(p)
    assert pick["slug"] == "free-one"  # skips paid and recently solved
    assert "Suggested next: Free One" in lc.summary_text(p, pick)


def test_leetcode_needs_username():
    with pytest.raises(lc.LeetCodeError):
        lc.profile("")


# ---- GitHub ------------------------------------------------------------------

def test_github_summary_with_mock_transport():
    old = "2020-01-01T00:00:00Z"
    recent = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        assert req.headers["authorization"] == "Bearer tok"
        if path == "/user":
            return httpx.Response(200, json={"login": "me"})
        if path == "/user/repos":
            return httpx.Response(200, json=[{"full_name": "me/app", "private": True,
                                              "html_url": "u", "pushed_at": recent,
                                              "open_issues_count": 2, "default_branch": "main",
                                              "language": "Python"}])
        if path.endswith("/actions/runs"):
            return httpx.Response(200, json={"workflow_runs": [
                {"name": "tests", "status": "completed", "conclusion": "failure",
                 "html_url": "x"}]})
        if path.endswith("/branches"):
            return httpx.Response(200, json=[{"name": "main", "commit": {"sha": "a"}},
                                             {"name": "old-idea", "commit": {"sha": "b"}}])
        if "/commits/" in path:
            return httpx.Response(200, json={"commit": {"committer": {"date": old}}})
        if path == "/search/issues":
            q = req.url.params["q"]
            if "author:me" in q:
                return httpx.Response(200, json={"items": [{
                    "title": "WIP", "repository_url": "https://api.github.com/repos/me/app",
                    "number": 7, "html_url": "p", "updated_at": old}]})
            return httpx.Response(200, json={"items": []})
        return httpx.Response(404)

    g = gh.GitHub("tok")
    g._c = httpx.Client(base_url=gh.API, transport=httpx.MockTransport(handler),
                        headers=g._c.headers)
    s = g.summary()
    assert s["failing_ci"] == ["me/app"]
    assert s["repos"][0]["stale_branches"][0]["name"] == "old-idea"
    assert s["my_open_prs"][0]["forgotten"] is True
    text = gh.summary_text(s)
    assert "Failing CI: me/app" in text and "no activity 14+ days" in text


# ---- Hub + agent ---------------------------------------------------------------

def _hub(monkeypatch):
    config.ensure_home()
    cfg = config.load()
    cfg.leetcode_username = "u"
    log = EventLog(config.db_path(), config.logs_dir())
    ks = KeyStore(config.db_path(), DictBackend())
    hub = Hub(cfg, ks, log)
    calls = {"mail": 0}

    def fake_mail(q, n):
        calls["mail"] += 1
        return [{"id": "1", "from": "Org <o@x>", "subject": "Hackathon deadline Jan 5",
                 "snippet": "Submit by Jan 5", "unread": True, "important": True,
                 "t": time.time(), "date": "", "thread": "t"}]

    monkeypatch.setattr(gg, "gmail_search", fake_mail)
    monkeypatch.setattr(gg, "calendar_upcoming", lambda days: [
        {"id": "e", "summary": "Standup", "start": "2026-12-19T10:00:00", "end": "",
         "all_day": False, "location": "", "url": ""}])

    def no_tasks():
        raise gg.NeedsLogin("Google sign-in expired")

    monkeypatch.setattr(gg, "tasks_list", no_tasks)
    monkeypatch.setattr(lc, "profile", lambda u: lc_profile())
    monkeypatch.setattr(lc, "suggest", lambda p: None)
    return hub, log, ks, calls


def lc_profile():
    return {"username": "u", "ranking": 1, "solved": {"All": 5}, "streak": 2, "active_days": 3,
            "submitted_today": 0, "recent": [], "weak_topics": [
                {"name": "Graph", "slug": "graph", "solved": 0}]}


def test_hub_caches_and_isolates_failures(monkeypatch):
    hub, *_ , calls = _hub(monkeypatch)
    asyncio.run(hub.mail())
    asyncio.run(hub.mail())
    assert calls["mail"] == 1  # cached
    b = asyncio.run(hub.brief())
    assert b["mail"]["ok"] and b["calendar"]["ok"]
    assert not b["tasks"]["ok"] and "expired" in b["tasks"]["error"]
    assert not b["github"]["ok"]  # no token
    text = brief_text(b)
    assert "Standup" in text and "Unavailable: tasks" in text
    with pytest.raises(ConnectorError):
        asyncio.run(hub.tasks())


def _agent(monkeypatch):
    hub, log, ks, _ = _hub(monkeypatch)
    ks.add("groq", "g1", "s1")
    clients = {"groq": ScriptedCloud("groq", {}), "ollama": FakeLocal()}
    router = Router(hub.cfg, log, ks, clients)
    return Agent(log, router, hub=hub), clients


def _chat(agent, text):
    out = []

    async def send(m):
        out.append(m)

    asyncio.run(agent.chat([{"role": "user", "content": text}], "you", send))
    return out


def test_mail_question_uses_gmail_and_stays_local(monkeypatch):
    agent, clients = _agent(monkeypatch)
    out = _chat(agent, "any important emails?")
    tools = [m["event"]["summary"] for m in out
             if m["type"] == "event" and m["event"]["type"] == "tool_call"]
    assert any("gmail.search" in t for t in tools)
    assert clients["groq"].calls == [] and clients["ollama"].calls == 1


def test_leetcode_question_can_use_cloud(monkeypatch):
    agent, clients = _agent(monkeypatch)
    out = _chat(agent, "how is my leetcode streak?")
    assert clients["groq"].calls == ["s1"]
    assert any(m["type"] == "event" and "leetcode.profile" in m["event"]["summary"] for m in out)
