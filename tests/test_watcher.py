import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "check_deadlines", Path(__file__).parents[1] / "watcher" / "check_deadlines.py"
)
cd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cd)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


def iso(dt):
    return dt.isoformat()


def test_24h_and_1h_windows():
    data = {"deadlines": [
        {"title": "A", "due": iso(NOW + timedelta(hours=23, minutes=50))},
        {"title": "B", "due": iso(NOW + timedelta(minutes=45))},
        {"title": "C", "due": iso(NOW + timedelta(hours=5))},
        {"title": "D", "due": iso(NOW - timedelta(hours=1))},
    ]}
    titles = [a["title"] for a in cd.due_alerts(data, NOW)]
    assert titles == ["⏰ A", "⏰ B"]


def test_heartbeat_once():
    stale = {"updated_at": iso(NOW - timedelta(hours=12, minutes=10)), "deadlines": []}
    older = {"updated_at": iso(NOW - timedelta(hours=14)), "deadlines": []}
    assert len(cd.due_alerts(stale, NOW)) == 1
    assert cd.due_alerts(older, NOW) == []


def test_bad_entries_skipped():
    assert cd.due_alerts({"deadlines": [{"title": "x"}, {"due": "garbage"}]}, NOW) == []
