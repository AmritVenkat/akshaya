import asyncio
from datetime import date, timedelta

import pytest

from akshaya.connectors import health as hl


class Resp:
    def __init__(self, body, status=200, text=""):
        self._b, self.status_code, self.text = body, status, text or str(body)

    def json(self):
        return self._b


class FakeSession:
    """Pretends to be the Health API: pages of data points per data type."""

    def __init__(self, pages: dict, status=200, text=""):
        self.pages, self.calls, self.status, self.text = pages, [], status, text

    def get(self, url, params=None, timeout=None):
        self.calls.append((url.rsplit("/dataTypes/", 1)[1], dict(params or {})))
        if self.status != 200:
            return Resp({}, self.status, self.text)
        dtype = url.split("/dataTypes/")[1].split("/")[0]
        pages = self.pages.get(dtype, [[]])
        i = int((params or {}).get("pageToken") or 0)
        body = {"dataPoints": pages[i]}
        if i + 1 < len(pages):
            body["nextPageToken"] = str(i + 1)
        return Resp(body)


T = date.today()
D0, D1 = T.isoformat(), (T - timedelta(days=1)).isoformat()


def test_steps_add_up_per_day_across_pages():
    s = FakeSession({"steps": [
        [{"steps": {"interval": {"civilStartTime": f"{D1}T08:00:00"}, "count": "1200"}},
         {"steps": {"interval": {"civilStartTime": f"{D1}T18:00:00"}, "count": "800"}}],
        [{"steps": {"interval": {"civilStartTime": {"date": {"year": T.year, "month": T.month,
                                                             "day": T.day}}}, "count": 345}}],
    ]})
    assert hl.steps_by_day(s, 7) == {D1: 2000, D0: 345}
    assert s.calls[0][1]["filter"].startswith("steps.interval.civil_start_time >=")
    assert s.calls[1][1]["pageToken"] == "1"


def test_sleep_hours_by_night_and_heart_rate():
    s = FakeSession({
        "sleep": [[{"sleep": {"interval": {"startTime": f"{D1}T17:30:00Z",
                                           "endTime": f"{D0}T01:00:00Z"}}}]],
        "daily-resting-heart-rate": [[{"dailyRestingHeartRate": {
            "date": {"year": T.year, "month": T.month, "day": T.day}, "beatsPerMinute": 61}}]],
    })
    assert hl.sleep_by_night(s, 7) == {D0: 7.5}
    assert hl.resting_hr(s, 7) == {D0: 61}


def test_summary_text_reads_well():
    txt = hl.summary_text({"steps": {D1: 2000, D0: 4000}, "sleep": {D0: 7.5},
                           "resting_hr": {D0: 61}})
    assert "Steps today: 4,000" in txt and "Average over 2 days: 3,000" in txt
    assert "7.5 h" in txt and "61" in txt
    assert hl.summary_text({}) == "No fitness data in the last week."


def test_setup_errors_are_plain():
    with pytest.raises(hl.NotSetUp, match="Google Health app"):
        hl.steps_by_day(FakeSession({}, 400, '{"error": {"status": "ACCOUNT_NOT_LINKED"}}'))
    with pytest.raises(hl.NeedsLogin):
        hl.steps_by_day(FakeSession({}, 401))


def test_summary_keeps_going_when_one_part_fails(monkeypatch):
    class Half(FakeSession):
        def get(self, url, params=None, timeout=None):
            if "heart" in url:
                return Resp({}, 500)
            return super().get(url, params, timeout)

    monkeypatch.setattr(hl, "_session", lambda: Half({"steps": [[]], "sleep": [[]]}))
    out = hl.summary(7)
    assert out["steps"] == {} and out["resting_hr"] == {} and out["errors"]


def test_hub_blocks_health_in_local_only_mode():
    from akshaya.hub import ConnectorError
    from tests.test_phase5 import setup

    cfg, log, ks, router, mem, ap, hub, model = setup()
    with pytest.raises(ConnectorError, match="local-only"):
        asyncio.run(hub.health(7, privacy=True))
    log.close()


def test_fitness_question_stays_local(monkeypatch):
    from akshaya.agent import Agent
    from tests.test_phase5 import setup

    cfg, log, ks, router, mem, ap, hub, model = setup()
    monkeypatch.setattr(hl, "summary", lambda days: {"steps": {D0: 5000}})
    agent = Agent(log, router, mem, hub=hub)
    out = []

    async def send(m):
        out.append(m)

    asyncio.run(agent.chat([{"role": "user", "content": "how many steps did I walk today?"}], "you", send))
    assert out[-1]["type"] == "done" and out[-1]["private"] is True
    log.close()
