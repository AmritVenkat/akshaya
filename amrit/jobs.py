"""Recurring jobs: a saved recipe or a plain request, run on a schedule.

Stored in ~/.amrit/jobs.json. This module only keeps the list and does the date math; the
daemon runs due jobs through the normal chat (so changes still need a Yes on a card) and
delivers the answer. All times are the laptop's local time.

Schedules: "daily 08:00", "weekdays 08:00", "weekends 10:30", "mon,wed,fri 18:00",
"every 30m", "every 2h" (at least 15 minutes).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from amrit import config, recipes
from amrit.redact import redact, redact_obj

MAX_JOBS = 30
MAX_TITLE = 80
MIN_EVERY_M = 15
MAX_EVERY_M = 7 * 24 * 60
GRACE_S = 120   # a slot this fresh is "on time", even with catch_up_hours = 0

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
GROUPS = {"daily": tuple(range(7)), "weekdays": tuple(range(5)), "weekends": (5, 6)}
EXAMPLES = ('"daily 08:00", "weekdays 08:00", "weekends 10:30", "mon,wed,fri 18:00", '
            '"every 30m" or "every 2h"')

_LOCK = threading.RLock()


# ---- schedules (pure) ---------------------------------------------------------

def parse(schedule: str) -> tuple:
    """("every", minutes) or ("at", weekdays, hour, minute). Raises ValueError."""
    words = str(schedule or "").lower().split()
    bad = ValueError(f"I don't understand the schedule {str(schedule)[:40]!r}. Use {EXAMPLES}.")
    if len(words) != 2:
        raise bad
    when, at = words
    if when == "every":
        m = re.fullmatch(r"(\d{1,5})([mh])", at)
        if not m:
            raise bad
        minutes = int(m.group(1)) * (60 if m.group(2) == "h" else 1)
        if minutes < MIN_EVERY_M:
            raise ValueError(f"the shortest interval is every {MIN_EVERY_M}m")
        if minutes > MAX_EVERY_M:
            raise ValueError("the longest interval is every 168h (one week)")
        return ("every", minutes)
    if when in GROUPS:
        days = GROUPS[when]
    else:
        names = when.split(",")
        unknown = [n for n in names if n not in DAYS]
        if unknown:
            raise ValueError(f"unknown day {unknown[0][:20]!r}: use mon, tue, wed, thu, fri, "
                             "sat, sun (comma separated), daily, weekdays or weekends")
        days = tuple(sorted({DAYS.index(n) for n in names}))
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", at)
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError(f"{at[:20]!r} is not a time: use 24-hour HH:MM, like 08:00 or 18:30")
    return ("at", days, int(m.group(1)), int(m.group(2)))


def normalize(schedule: str) -> str:
    p = parse(schedule)
    if p[0] == "every":
        m = p[1]
        return f"every {m // 60}h" if m % 60 == 0 else f"every {m}m"
    _, days, hour, minute = p
    name = next((n for n, d in GROUPS.items() if d == days), None)
    return f"{name or ','.join(DAYS[d] for d in days)} {hour:02d}:{minute:02d}"


def describe(schedule: str) -> str:
    p = parse(schedule)
    if p[0] == "every":
        m = p[1]
        if m % 60:
            return f"every {m} minutes"
        return "every hour" if m == 60 else f"every {m // 60} hours"
    _, days, hour, minute = p
    at = f"at {hour}:{minute:02d}"
    special = {GROUPS["daily"]: "every day", GROUPS["weekdays"]: "every weekday",
               GROUPS["weekends"]: "every weekend day"}
    if days in special:
        return f"{special[days]} {at}"
    names = [DAYS[d].title() for d in days]
    joined = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    return f"every {joined} {at}"


def _slot(days: tuple, hour: int, minute: int, now: datetime, step: int) -> datetime:
    """The nearest slot strictly after `now` (step 1), or at or before it (step -1)."""
    for offset in range(9):
        day = now.date() + timedelta(days=offset * step)
        at = datetime(day.year, day.month, day.day, hour, minute)
        if day.weekday() in days and (at > now if step > 0 else at <= now):
            return at
    raise AssertionError("a week always holds a slot")


def next_run(schedule: str, now: datetime) -> datetime:
    p = parse(schedule)
    if p[0] == "every":
        return now + timedelta(minutes=p[1])
    return _slot(*p[1:], now, 1)


def missed(schedule: str, due: float, now: float) -> tuple[float, float]:
    """For a job whose slot `due` has passed: (the latest passed slot, the next one)."""
    p = parse(schedule)
    if p[0] == "every":   # keeps the job's own rhythm
        step = p[1] * 60
        last = due + (now - due) // step * step
        return last, last + step
    at = datetime.fromtimestamp(now)
    return (max(due, _slot(*p[1:], at, -1).timestamp()),
            _slot(*p[1:], at, 1).timestamp())


# ---- store ---------------------------------------------------------------------

def path() -> Path:
    return config.home() / "jobs.json"


def _load() -> dict:
    empty = {"jobs": [], "next_id": 1}
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except FileNotFoundError:
        return empty
    except ValueError:   # damaged: keep it aside instead of writing over it
        os.replace(path(), path().with_suffix(".bad"))
        return empty
    return {**empty, **data}


def _write(data: dict) -> None:
    from amrit.daemon import _owner_only

    path().parent.mkdir(parents=True, exist_ok=True)
    tmp = path().with_suffix(".tmp")
    tmp.write_text("", encoding="utf-8")
    _owner_only(tmp)   # before the content goes in; the rename keeps it
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path())


def list_all() -> list[dict]:
    with _LOCK:
        return _load()["jobs"]


def get(job_id) -> dict | None:
    return next((j for j in list_all() if str(j["id"]) == str(job_id).strip().lstrip("#")), None)


def add(schedule: str, recipe: str | None = None, prompt: str | None = None,
        title: str | None = None, now: float | None = None) -> dict:
    """Store a job for one recipe or one prompt. Raises ValueError with a friendly message."""
    schedule = normalize(schedule)
    recipe, prompt = str(recipe or "").strip().lower(), str(prompt or "").strip()
    if bool(recipe) == bool(prompt):
        raise ValueError("a job needs either a recipe name or a prompt")
    if recipe:
        rec = recipes.get(recipe)
        if rec is None:
            raise ValueError(f"no recipe named {recipe[:40]!r} (amrit recipe list)")
        what, fallback = {"recipe": rec["name"]}, rec["title"]
    else:
        if len(prompt) > recipes.MAX_PROMPT or len(redact(prompt)) > recipes.MAX_PROMPT:
            raise ValueError(f"a job prompt can be at most {recipes.MAX_PROMPT} characters")
        what, fallback = {"prompt": prompt}, recipes.suggest(prompt, [])["title"]
    title = " ".join(redact(str(title or "")).split()) or fallback
    now = time.time() if now is None else now
    with _LOCK:
        data = _load()
        if len(data["jobs"]) >= MAX_JOBS:
            raise ValueError(f"you already have {MAX_JOBS} jobs: remove one first")
        job = redact_obj({
            "id": int(data["next_id"]), "title": title[:MAX_TITLE], **what,
            "schedule": schedule, "paused": False, "created": now,
            "last_run": None, "last_ok": None,
            "next_run": next_run(schedule, datetime.fromtimestamp(now)).timestamp()})
        data["jobs"].append(job)
        data["next_id"] = job["id"] + 1   # ids are never reused
        _write(data)
        return job


def _update(job_id, change) -> dict | None:
    with _LOCK:
        data = _load()
        for job in data["jobs"]:
            if str(job["id"]) == str(job_id).strip().lstrip("#"):
                change(job)
                _write(data)
                return job
        return None


def set_paused(job_id, paused: bool, now: float | None = None) -> dict | None:
    def change(job):
        if job["paused"] and not paused:   # slots that passed while paused stay skipped
            at = datetime.fromtimestamp(time.time() if now is None else now)
            job["next_run"] = next_run(job["schedule"], at).timestamp()
        job["paused"] = paused

    return _update(job_id, change)


def delete(job_id) -> bool:
    with _LOCK:
        data = _load()
        kept = [j for j in data["jobs"] if str(j["id"]) != str(job_id).strip().lstrip("#")]
        if len(kept) == len(data["jobs"]):
            return False
        data["jobs"] = kept
        _write(data)
        return True


def record(job_id, ok: bool, when: float | None = None) -> None:
    _update(job_id, lambda j: j.update(last_run=time.time() if when is None else when,
                                       last_ok=ok))


def claim_due(catch_up_hours: float, now: float | None = None) -> list[int]:
    """Ids to run now. next_run moves forward (and is saved) before anything runs, so a
    slot can never run twice. Slots missed by more than catch_up_hours are skipped."""
    now = time.time() if now is None else now
    window = max(GRACE_S, catch_up_hours * 3600)
    with _LOCK:
        data = _load()
        run, changed = [], False
        for job in data["jobs"]:
            if job.get("paused") or job.get("next_run", 0) > now:
                continue
            try:
                last, job["next_run"] = missed(job["schedule"], job["next_run"], now)
            except (ValueError, KeyError):   # hand-edited file: stop this job, keep the rest
                job["paused"] = True
                changed = True
                continue
            changed = True
            if now - last <= window:
                run.append(job["id"])
        if changed:
            _write(data)
        return run
