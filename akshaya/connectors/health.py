"""Fitness from the Google Health API (the successor of Google Fit): steps, sleep and
resting heart rate. Read-only.

  * Uses the same OAuth client file as Gmail (~/.akshaya/credentials.json) but its OWN
    sign-in, with only the three read-only health scopes. `akshaya health login`.
    The refresh token goes into the OS keyring under "google-health:oauth".
  * One-time setup in Google Cloud: enable "Google Health API", add the three scopes on
    the consent screen, keep yourself as a test user. Then sign in once to the Google
    Health app on your phone, or the API answers ACCOUNT_NOT_LINKED.
  * Testing-mode sign-ins expire after 7 days, like Gmail's.
  * Local-only mode blocks these calls. Health data counts as private: chats that use it
    stay on the local model.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from akshaya.naming import bot_name
from akshaya.connectors import google as gg

BASE = "https://health.googleapis.com/v4/users/me"
SCOPES = [
    "https://www.googleapis.com/auth/googlehealth.activity_and_fitness.readonly",
    "https://www.googleapis.com/auth/googlehealth.sleep.readonly",
    "https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.readonly",
]
KEYRING_USER = "google-health:oauth"


class HealthError(RuntimeError):
    pass


class NotSetUp(HealthError):
    """A one-time setup step is missing (API off, Health app never signed in)."""


NeedsLogin = gg.NeedsLogin


def login() -> str:
    """Interactive browser sign-in with the health scopes only. Run from the CLI."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    f = gg.client_file()
    if not f.exists():
        raise NeedsLogin(f"Put your OAuth client file at {f} first (Desktop app type).")
    flow = InstalledAppFlow.from_client_secrets_file(str(f), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True,
                                  authorization_prompt_message="Opening your browser for Google Health…",
                                  success_message=f"{bot_name()} can now read your fitness data. You can close this tab.")
    if not creds.refresh_token:
        raise NeedsLogin(f"Google returned no refresh token; remove {bot_name()}'s access at "
                         "myaccount.google.com/permissions and log in again.")
    gg._keyring().set_password(gg.SERVICE, KEYRING_USER, json.dumps(
        {"refresh_token": creds.refresh_token, "scopes": list(creds.scopes or SCOPES)}))
    return "Google Health"


def logout() -> None:
    try:
        gg._keyring().delete_password(gg.SERVICE, KEYRING_USER)
    except Exception:
        pass


def is_connected() -> bool:
    return bool(gg._keyring().get_password(gg.SERVICE, KEYRING_USER))


def credentials():
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    raw = gg._keyring().get_password(gg.SERVICE, KEYRING_USER)
    if not raw:
        raise NeedsLogin("Fitness isn't connected. Run: akshaya health login")
    f = gg.client_file()
    if not f.exists():
        raise NeedsLogin(f"OAuth client file missing: {f}")
    info = json.loads(f.read_text(encoding="utf-8"))
    client = info.get("installed") or info.get("web") or {}
    saved = json.loads(raw)
    creds = Credentials(None, refresh_token=saved["refresh_token"],
                        token_uri=client.get("token_uri", "https://oauth2.googleapis.com/token"),
                        client_id=client["client_id"], client_secret=client["client_secret"],
                        scopes=saved.get("scopes", SCOPES))
    try:
        creds.refresh(Request())
    except RefreshError as e:
        raise NeedsLogin("Google Health sign-in expired (Testing apps last 7 days). "
                         "Run: akshaya health login") from e
    return creds


def _session():
    from google.auth.transport.requests import AuthorizedSession

    return AuthorizedSession(credentials())


def _check(r) -> dict:
    if r.status_code == 400 and "ACCOUNT_NOT_LINKED" in r.text:
        raise NotSetUp("Open the Google Health app on your phone and sign in once, then try again.")
    if r.status_code == 403 and "SERVICE_DISABLED" in r.text:
        raise NotSetUp("Turn on \"Google Health API\" in Google Cloud for your OAuth project.")
    if r.status_code in (401, 403):
        raise NeedsLogin("Google Health refused access. Run: akshaya health login")
    if r.status_code >= 400:
        raise HealthError(f"Google Health error {r.status_code}")
    return r.json()


def _points(sess, data_type: str, flt: str, max_pages: int = 20) -> list[dict]:
    out, token = [], None
    for _ in range(max_pages):
        params = {"pageSize": 1000, "filter": flt}
        if token:
            params["pageToken"] = token
        body = _check(sess.get(f"{BASE}/dataTypes/{data_type}/dataPoints", params=params, timeout=30))
        out += body.get("dataPoints", [])
        token = body.get("nextPageToken")
        if not token:
            break
    return out


def _num(obj, keys) -> float | None:
    """First number under any of `keys`, searching nested dicts (API values may be strings)."""
    if isinstance(obj, dict):
        for k in keys:
            v = obj.get(k)
            if isinstance(v, (int, float)) or (isinstance(v, str) and v.replace(".", "", 1).isdigit()):
                return float(v)
        for v in obj.values():
            n = _num(v, keys)
            if n is not None:
                return n
    return None


def _day(interval: dict, end: bool = False) -> str | None:
    """The local calendar day of an interval: civil time when given, else the UTC time."""
    for k in (("civilEndTime", "endTime") if end else ("civilStartTime", "startTime")):
        v = interval.get(k)
        if isinstance(v, str) and len(v) >= 10:
            return v[:10]
        if isinstance(v, dict) and isinstance(v.get("date"), dict):
            d = v["date"]
            return f"{int(d['year']):04d}-{int(d['month']):02d}-{int(d['day']):02d}"
    return None


def _time(v) -> datetime | None:
    if isinstance(v, str):
        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def steps_by_day(sess, days: int = 7) -> dict[str, int]:
    start = (date.today() - timedelta(days=days - 1)).isoformat()
    total: dict[str, int] = defaultdict(int)
    for p in _points(sess, "steps", f'steps.interval.civil_start_time >= "{start}"'):
        s = p.get("steps") or {}
        d, n = _day(s.get("interval") or {}), _num(s, ("count",))
        if d and n is not None and d >= start:
            total[d] += int(n)
    return dict(sorted(total.items()))


def sleep_by_night(sess, days: int = 7) -> dict[str, float]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    hours: dict[str, float] = defaultdict(float)
    for p in _points(sess, "sleep", f'sleep.interval.end_time >= "{since}"'):
        iv = (p.get("sleep") or {}).get("interval") or {}
        a, b = _time(iv.get("startTime")), _time(iv.get("endTime"))
        d = _day(iv, end=True)
        if a and b and d and b > a:
            hours[d] += (b - a).total_seconds() / 3600
    return {d: round(h, 1) for d, h in sorted(hours.items())}


def resting_hr(sess, days: int = 7) -> dict[str, int]:
    start = (date.today() - timedelta(days=days - 1)).isoformat()
    out: dict[str, int] = {}
    for p in _points(sess, "daily-resting-heart-rate",
                     f'daily_resting_heart_rate.date >= "{start}"'):
        v = p.get("dailyRestingHeartRate") or p
        d = v.get("date")
        day = (f"{int(d['year']):04d}-{int(d['month']):02d}-{int(d['day']):02d}"
               if isinstance(d, dict) else (d[:10] if isinstance(d, str) else None))
        bpm = _num(v, ("beatsPerMinute", "bpm", "value"))
        if day and bpm:
            out[day] = int(bpm)
    return dict(sorted(out.items()))


def summary(days: int = 7) -> dict:
    """Steps per day, sleep per night and resting heart rate for the last `days` days.
    Each part fails on its own (no watch = no heart rate, that's fine)."""
    sess = _session()
    out: dict = {"days": days}
    for name, fn in (("steps", steps_by_day), ("sleep", sleep_by_night), ("resting_hr", resting_hr)):
        try:
            out[name] = fn(sess, days)
        except NotSetUp:
            raise
        except HealthError as e:
            out[name] = {}
            out.setdefault("errors", []).append(f"{name}: {e}")
    return out


def summary_text(s: dict) -> str:
    """Plain lines for the prompt and the CLI."""
    lines = []
    st = s.get("steps") or {}
    if st:
        today = st.get(date.today().isoformat(), 0)
        avg = sum(st.values()) // max(1, len(st))
        lines.append(f"Steps today: {today:,}. Average over {len(st)} days: {avg:,}.")
        lines.append("Steps by day: " + ", ".join(f"{d[5:]} {n:,}" for d, n in st.items()))
    sl = s.get("sleep") or {}
    if sl:
        last_d, last_h = list(sl.items())[-1]
        lines.append(f"Last night's sleep ({last_d[5:]}): {last_h} h. Average: "
                     f"{round(sum(sl.values()) / len(sl), 1)} h.")
    hr = s.get("resting_hr") or {}
    if hr:
        lines.append("Resting heart rate: " + ", ".join(f"{d[5:]} {b}" for d, b in hr.items()) + " bpm")
    return "\n".join(lines) or "No fitness data in the last week."
