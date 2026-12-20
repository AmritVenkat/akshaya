import asyncio
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from akshaya import feeds, morning
from akshaya.hub import ConnectorError
from tests.test_phase5 import setup


def H(name, days, reg=100, prize=1000, mode="online", theme="AI", source="devpost"):
    return {"name": name, "url": f"https://{name.lower().replace(' ', '-')}.devpost.com/",
            "deadline": (date(2027, 1, 1) + timedelta(days=days)).isoformat(), "mode": mode,
            "location": "", "prize": f"${prize}", "prize_usd": prize, "theme": theme, "org": "",
            "registrations": reg, "source": source}


def test_devpost_dates():
    assert feeds.devpost_end("Dec 06 - 20, 2026") == "2026-12-20"
    assert feeds.devpost_end("Oct 17 - Dec 20, 2026") == "2026-12-20"
    assert feeds.devpost_end("Dec 19, 2026 - Jan 05, 2027") == "2027-01-05"
    assert feeds.devpost_end("whenever") is None


def test_rank_skips_hardware_closing_and_duplicates():
    items = [H("Big AI Hack", 20, reg=5000), H("Small Hack", 20, reg=5),
             H("Robotics Cup", 20, reg=9000), H("Too Soon", 1), H("Too Far", 200),
             H("Big AI Hack", 21, source="unstop"), H("Maker", 20, theme="IoT, hardware")]
    r = feeds.rank_hackathons(items, today=date(2027, 1, 1))
    assert [h["name"] for h in r] == ["Big AI Hack", "Small Hack"]
    assert r[0]["days_left"] == 20


class FakeHub:
    async def leetcode(self, emit=None, force=False):
        return {"streak": 0, "submitted_today": 0}, {"title": "Two Sum", "difficulty": "Easy",
                                                     "topic": "Array", "url": "https://leetcode.com/problems/two-sum/"}

    async def github(self, emit=None, force=False):
        now = datetime.now().timestamp()
        return {"repos": [{"name": "me/crash-unit", "pushed_t": now - 9 * 86400}],
                "failing_ci": [], "review_requests": []}

    async def tasks(self, emit=None, force=False):
        return [{"title": "old thing", "due": "2000-01-01T00:00:00Z"}]

    async def calendar(self, days=1, emit=None, force=False):
        return []

    async def health(self, days=7, emit=None, force=False, privacy=False):
        raise ConnectorError("not set up")


def test_morning_drop_builds_cards_news_and_insights(monkeypatch):
    cfg, log, ks, router, mem, ap, hub, model = setup({"pick the morning tech news": "• X launched — big deal\n  https://x.example/a"})
    monkeypatch.setattr(feeds, "hackathons", lambda today=None, errors=None: feeds.rank_hackathons(
        [H("Alpha Hack", 30, reg=900), H("Beta Hack", 40)], date.today() - timedelta(days=0)) or [
        {**H("Alpha Hack", 30), "days_left": 30, "score": 5}])
    monkeypatch.setattr(feeds, "hacker_news", lambda n=8, hours=30: [
        {"title": "X launched", "url": "https://x.example/a", "points": 500, "comments": 9, "discuss": ""}])
    m = morning.Morning(cfg, router, FakeHub(), ap)

    async def emit(*a, **k):
        pass

    d = asyncio.run(m.build(emit))
    assert d["hackathons"]["cards"] and ap.list()[0]["kind"] == "hackathon"
    assert "https://x.example/a" in d["news"]["text"]
    ins = "\n".join(d["insights"])
    assert "streak is at 0" in ins and "crash-unit in 9 days" in ins and "overdue" in ins
    assert "🏆 Hackathons" in d["text"] and "💡 Insights" in d["text"]
    assert morning.load()["text"] == d["text"]
    # a second drop makes no duplicate cards
    d2 = asyncio.run(m.build(emit))
    assert d2["hackathons"]["cards"] == []
    log.close()


def test_morning_drop_local_only_skips_web(monkeypatch):
    cfg, log, ks, router, mem, ap, hub, model = setup()
    router.set_privacy(True)

    def boom(*a, **k):
        raise AssertionError("no web in local-only mode")

    monkeypatch.setattr(feeds, "hackathons", boom)
    monkeypatch.setattr(feeds, "hacker_news", boom)
    m = morning.Morning(cfg, router, FakeHub(), ap)

    async def emit(*a, **k):
        pass

    d = asyncio.run(m.build(emit))
    assert d["sections"] == ["insights", "today"] and "hackathons" not in d
    log.close()


def test_news_ignores_model_links_that_were_not_in_the_feed(monkeypatch):
    cfg, log, ks, router, mem, ap, hub, model = setup({"pick the morning tech news": "• Fake — x\n  https://made.up/z"})
    monkeypatch.setattr(feeds, "hacker_news", lambda n=8, hours=30: [
        {"title": "Real story", "url": "https://real.example/1", "points": 10, "comments": 0, "discuss": ""}])
    m = morning.Morning(cfg, router, FakeHub(), ap)

    async def emit(*a, **k):
        pass

    n = asyncio.run(m.news(emit))
    assert "made.up" not in n["text"] and "https://real.example/1" in n["text"]
    log.close()


def test_cloud_window_and_tz():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "watcher"))
    import morning_cloud as mc

    ist = mc.parse_tz("+05:30")
    at = lambda h, m: datetime(2027, 1, 5, h, m, tzinfo=ist)
    assert not mc.in_window(at(8, 10), 8)
    assert mc.in_window(at(8, 30), 8) and mc.in_window(at(10, 59), 8)
    assert not mc.in_window(at(11, 0), 8)
    assert mc.parse_tz("-04:00").utcoffset(None) == timedelta(hours=-4)
    assert datetime(2027, 1, 5, 3, 0, tzinfo=timezone.utc).astimezone(ist).hour == 8


def test_morning_chat_intent():
    from akshaya.agent import MORNING_INTENT

    assert MORNING_INTENT.search("good morning") and MORNING_INTENT.search("show my morning drop")
    assert not MORNING_INTENT.search("good morning, write a binary search for me")
