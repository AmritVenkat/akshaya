import asyncio
import json
from datetime import date, timedelta

import pytest

from amrit import actions, config, phone
from amrit.approvals import Approvals, dedupe_key
from amrit.agent import Agent
from amrit.connectors import google as gg
from amrit.events import EventLog
from amrit.hub import Hub
from amrit.keys import KeyStore
from amrit.llm import CallStats
from amrit.memory import Memory
from amrit.router import Router
from amrit.scout import Scout, clean_candidates, parse_json_list
import amrit.scout as scout_mod
from tests.fakes import DictBackend, FakeLocal

SOON = (date.today() + timedelta(days=20)).isoformat()
PAST = (date.today() - timedelta(days=3)).isoformat()


class PromptModel:
    """Fake cloud model that answers by looking at the system prompt."""
    provider = "groq"
    model = "fake"

    def __init__(self, answers):
        self.answers = answers
        self.calls = []
        self.last_stats = CallStats("groq", "fake", 1, 1, 0.01)

    async def stream(self, messages, api_key):
        system = messages[0]["content"]
        self.calls.append(system[:30])
        for key, ans in self.answers.items():
            if key in system:
                yield ans
                return
        yield "[]"


def setup(answers=None):
    config.ensure_home()
    cfg = config.load()
    log = EventLog(config.db_path(), config.logs_dir())
    ks = KeyStore(config.db_path(), DictBackend())
    ks.add("groq", "g1", "s1")
    model = PromptModel(answers or {})
    router = Router(cfg, log, ks, {"groq": model, "groq-fast": model, "ollama": FakeLocal()})
    mem = Memory(log._db, log._lock)
    ap = Approvals(log._db, log._lock)
    hub = Hub(cfg, ks, log)
    return cfg, log, ks, router, mem, ap, hub, model


# ---- approvals --------------------------------------------------------------

def test_cards_dedupe_and_decide():
    _, log, _, _, _, ap, _, _ = setup()
    k = dedupe_key("hackathon", "XYZ Hack")
    cid = ap.add("hackathon", "XYZ Hack", {"deadline": SOON}, k, 8)
    assert cid and ap.add("hackathon", "XYZ Hack", {}, k) is None
    assert ap.pending_count() == 1
    ap.decide(cid, False, "you")
    assert ap.add("hackathon", "XYZ Hack again", {}, k) is None  # a No never returns
    with pytest.raises(ValueError):
        ap.decide(cid, True, "you")  # already decided
    assert ap.decisions("hackathon")[0]["status"] == "rejected"


def test_parse_json_list_tolerates_fences_and_commas():
    assert parse_json_list('```json\n[{"a": 1},]\n```') == [{"a": 1}]
    assert parse_json_list("sorry, none") == []


def test_clean_candidates_filters():
    _, _, _, _, _, ap, _, _ = setup()
    ap.add("hackathon", "Old One", {}, dedupe_key("hackathon", "oldone"))
    raw = [
        {"name": "Smart India Hackathon 2027", "deadline": SOON, "url": "https://sih.gov.in"},
        {"name": "smart india", "deadline": SOON},           # duplicate after normalizing
        {"name": "Expired Hack", "deadline": PAST},           # expired
        {"name": "Old One", "deadline": SOON},                # decided before
        {"name": "No Date Hack", "deadline": None, "url": "javascript:alert(1)"},
        {"name": "x"},                                        # too short
    ]
    out = clean_candidates(raw, ap)
    assert [c["name"] for c in out] == ["Smart India Hackathon 2027", "No Date Hack"]
    assert out[1]["url"] == ""  # non-http links dropped


# ---- scout end to end ----------------------------------------------------------

def test_scout_run_makes_ranked_cards(monkeypatch):
    extract = json.dumps([
        {"name": "AI for Good Hack", "deadline": SOON, "theme": "AI", "url": "https://a.dev",
         "mode": "online"},
        {"name": "Chemistry Olympiad Hack", "deadline": SOON, "theme": "chemistry"},
        {"name": "Gone Hack", "deadline": PAST},
    ])
    rank = json.dumps([{"i": 0, "score": 9, "why": "Matches your Python + AI projects"},
                       {"i": 1, "score": 2, "why": "Not your field"}])
    cfg, log, ks, router, mem, ap, hub, model = setup(
        {"Extract hackathons": extract, "You rank hackathons": rank})
    monkeypatch.setattr(scout_mod, "web_search",
                        lambda keys, q, n: [{"title": "t", "url": f"https://x/{q}", "snippet": "s"}])

    async def no_mail(*a, **k):
        from amrit.hub import ConnectorError
        raise ConnectorError("Google isn't connected")

    monkeypatch.setattr(hub, "mail", no_mail)
    s = Scout(cfg, router, ks, ap, mem, hub, log)
    res = asyncio.run(s.run("you"))
    assert res["new"] == 2 and len(res["cards"]) == 1
    card = ap.get(res["cards"][0])
    assert card["title"] == "AI for Good Hack" and card["score"] == 9
    assert "Python + AI" in card["payload"]["why"]
    assert any("gmail skipped" in n for n in res["notes"])
    # second run: already carded, nothing new
    assert asyncio.run(s.run("you"))["cards"] == []


def test_dry_run_makes_no_cards(monkeypatch):
    extract = json.dumps([{"name": "Dry Hack", "deadline": SOON}])
    cfg, log, ks, router, mem, ap, hub, _ = setup({"Extract hackathons": extract,
                                                  "You rank hackathons": '[{"i":0,"score":8}]'})
    monkeypatch.setattr(scout_mod, "web_search", lambda *a: [{"title": "t", "url": "u", "snippet": ""}])

    async def no_mail(*a, **k):
        return []

    monkeypatch.setattr(hub, "mail", no_mail)
    res = asyncio.run(Scout(cfg, router, ks, ap, mem, hub, log).run("you", dry_run=True))
    assert res["picked"] and res["cards"] == [] and ap.pending_count() == 0


# ---- executing an approved card --------------------------------------------------

def test_hackathon_yes_writes_task_event_note(monkeypatch, amrit_home):
    made = {}
    monkeypatch.setattr(gg, "create_task", lambda t, n, d: made.setdefault("task", (t, d)))

    def no_cal(*a, **k):
        raise gg.NeedsLogin("Google sign-in expired")

    monkeypatch.setattr(gg, "create_event", no_cal)
    card = {"id": 1, "kind": "hackathon", "title": "AI Hack",
            "payload": {"deadline": SOON, "url": "https://a.dev", "theme": "AI", "why": "fit"}}
    events = []

    async def emit(type, summary, **kw):
        events.append((type, summary))

    async def idea(c):
        return "Build a study amrit"

    status, result = asyncio.run(actions.execute(card, config.home(), emit, idea))
    assert status == "partial"
    assert made["task"] == ("Submit AI Hack", SOON)
    note = config.home() / "notes" / "hackathons" / "ai-hack.md"
    assert "Build a study amrit" in note.read_text(encoding="utf-8")
    assert "FAILED calendar.create" in result
    assert actions.plan(card)[1].startswith("Calendar all-day event")


# ---- phone replies -------------------------------------------------------------------

def test_phone_reply_parsing(monkeypatch):
    class R:
        status_code = 200
        text = "\n".join([
            json.dumps({"event": "open"}),
            json.dumps({"event": "message", "id": "a1", "message": "yes 4 abcDEF12"}),
            json.dumps({"event": "message", "id": "a2", "message": "rm -rf / please"}),
        ])

        def raise_for_status(self):
            pass

    monkeypatch.setattr(phone.httpx, "get", lambda *a, **k: R())
    replies, since = phone.poll_replies("https://ntfy.sh", "topic", "10m")
    assert replies == [(True, 4, "abcDEF12")] and since == "a2"


def test_daemon_decide_requires_pending_and_nonce(monkeypatch):
    from amrit.daemon import Daemon

    config.ensure_home()
    d = Daemon(config.load(), clients={"ollama": FakeLocal()},
               keys=KeyStore(config.db_path(), DictBackend()))
    monkeypatch.setattr(gg, "create_task", lambda *a: "t1")
    cid = d.approvals.add("task", "Buy milk", {"title": "Buy milk", "due": None})

    async def go():
        dry = await d.decide(cid, True, "you", dry_run=True)
        assert dry["plan"] and d.approvals.get(cid)["status"] == "pending"
        res = await d.decide(cid, True, "you")
        assert res["status"] == "done"
        with pytest.raises(ValueError):
            await d.decide(cid, True, "you")

    asyncio.run(go())
    d.log.close()


# ---- chat proposals ------------------------------------------------------------------

def test_chat_task_request_becomes_card_not_write(monkeypatch):
    answer = json.dumps({"kind": "task", "title": "Email the professor", "due": SOON,
                         "notes": ""})
    cfg, log, ks, router, mem, ap, hub, model = setup({"Turn the user's request": answer})
    called = []
    monkeypatch.setattr(gg, "create_task", lambda *a: called.append(a))
    agent = Agent(log, router, mem, hub=hub, approvals=ap)
    out = []

    async def send(m):
        out.append(m)

    asyncio.run(agent.chat([{"role": "user", "content": "remind me to email the professor on Friday"}],
                           "you", send))
    assert out[-1]["type"] == "done" and "card #" in out[-1]["text"]
    assert ap.list()[0]["title"] == "Email the professor"
    assert called == []  # nothing written before Yes


def test_local_only_mode_skips_web_search(monkeypatch):
    cfg, log, ks, router, mem, ap, hub, _ = setup({"Extract hackathons": "[]",
                                                  "You rank hackathons": "[]"})
    searched = []
    monkeypatch.setattr(scout_mod, "web_search", lambda *a: searched.append(a) or [])

    async def no_mail(*a, **k):
        return []

    monkeypatch.setattr(hub, "mail", no_mail)
    router.set_privacy(True)
    res = asyncio.run(Scout(cfg, router, ks, ap, mem, hub, log).run("you", dry_run=True))
    assert searched == []                      # nothing left the laptop
    assert any("local-only" in n for n in res["notes"])


def test_hackathon_cards_expire_after_their_deadline():
    _, log, _, _, _, ap, _, _ = setup()
    old = ap.add("hackathon", "Old Hack", {"deadline": "2026-12-21"}, "h-old")
    today = ap.add("hackathon", "Today Hack", {"deadline": "2026-12-24"}, "h-today")
    none = ap.add("hackathon", "No Date Hack", {}, "h-none")
    task = ap.add("task", "Old task", {"deadline": "2026-12-01"}, "t-old")
    assert ap.expire_past_deadline("2026-12-24") == ["Old Hack"]
    assert ap.get(old)["status"] == "expired" and ap.get(old)["decided_by"] == "deadline"
    assert {c["id"] for c in ap.list()} == {today, none, task}
    assert ap.add("hackathon", "Old Hack", {}, "h-old") is None    # never comes back
    assert ap.expire_past_deadline("2026-12-24") == []
    log.close()
