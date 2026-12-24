"""What happens after you press Yes. Each card kind has a planner and an executor.

`plan(card)` lists the steps in plain words (used for dry-run and for the card itself);
`execute(card)` performs them. Steps are independent: if Google is down, the note still
gets written and the card ends as `partial` with the reason.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Awaitable, Callable

from amrit.naming import bot_name
from amrit import agent_bridge, organize, recipes
from amrit.connectors import google as gg

Emit = Callable[..., Awaitable[None]]


def notes_dir(home: Path) -> Path:
    d = home / "notes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60] or "note"


def plan(card: dict) -> list[str]:
    p, kind = card["payload"], card["kind"]
    if kind == "hackathon":
        steps = [f"Google Task: \"Submit {card['title']}\" due {p.get('deadline') or 'no date'}"]
        if p.get("deadline"):
            steps.append(f"Calendar all-day event on {p['deadline']} with reminders 1 week "
                         "and 1 day before")
        steps.append(f"Note in ~/.amrit/notes/hackathons/{_slug(card['title'])}.md with the link "
                     "and a starter idea")
        return steps
    if kind == "task":
        return [f"Google Task: \"{p['title']}\"" + (f" due {p['due']}" if p.get("due") else "")]
    if kind == "event":
        return [f"Calendar event \"{p['summary']}\" at {p['start']}"]
    if kind == "draft":
        return [f"Gmail draft to {p['to']}: \"{p['subject']}\" (saved as draft, not sent)"]
    if kind == "organize":
        steps = [organize.describe(p)]
        steps += [f"{m['from']}  →  {m['to'].split('/')[0]}/" for m in p["moves"][:8]]
        if len(p["moves"]) > 8:
            steps.append(f"…and {len(p['moves']) - 8} more")
        if p.get("skipped"):
            steps.append(f"Leaves {p['skipped']} file(s) alone (still downloading, shortcuts or secrets)")
        steps.append("Nothing is overwritten. Say \"undo the last organize\" to put them back.")
        return steps
    if kind == "undo_organize":
        return [f"Move {p.get('count', '?')} file(s) back to where they were in "
                f"{Path(p.get('folder', '')).name}"]
    if kind == recipes.KIND:
        return [f"Save it as recipe \"{p['name']}\" in ~/.amrit/recipes.json",
                f"It will run: {p['prompt']}"]
    if kind == "claude_hooks":
        file = "~/.claude/settings.json"
        steps = [f"Change {file}" if p.get("exists") else f"Create {file}"]
        steps += [f"Add a {e} hook that runs: {p['command']}" for e in p["events"]]
        steps.append("Everything already in the file stays"
                     + (f"; a copy is saved as settings.json{agent_bridge.BACKUP_SUFFIX}"
                        if p.get("exists") else ""))
        return steps
    return [f"unknown card kind {kind}"]


async def execute(card: dict, home: Path, emit: Emit, idea_fn=None) -> tuple[str, str]:
    """Run the approved card. Returns (status, result text)."""
    import asyncio

    p, kind = card["payload"], card["kind"]
    done: list[str] = []
    failed: list[str] = []

    async def step(label: str, fn, *args):
        await emit("tool_call", label, tool=label.split()[0])
        try:
            res = await asyncio.to_thread(fn, *args)
            await emit("tool_result", f"{label.split()[0]} ok", tool=label.split()[0])
            done.append(label)
            return res
        except Exception as e:
            msg = str(e) if isinstance(e, gg.NeedsLogin) else f"{type(e).__name__}: {str(e)[:120]}"
            await emit("tool_result", f"{label.split()[0]} failed: {msg}", ok=False)
            failed.append(f"{label}: {msg}")
            return None

    if kind == "hackathon":
        deadline = p.get("deadline")
        notes = f"{p.get('url', '')}\n{p.get('theme', '')}".strip()
        await step("tasks.create", gg.create_task, f"Submit {card['title']}", notes, deadline)
        if deadline:
            await step("calendar.create", lambda: gg.create_event(
                f"⏰ {card['title']} deadline", deadline, None,
                f"{p.get('url', '')}\n\n{p.get('why', '')}", True, [7 * 24 * 60, 24 * 60]))
        idea = ""
        if idea_fn:
            try:
                idea = await idea_fn(card)
            except Exception:
                idea = ""
        f = notes_dir(home) / "hackathons" / f"{_slug(card['title'])}.md"
        body = (f"# {card['title']}\n\n- Link: {p.get('url', '-')}\n- Deadline: {deadline or '-'}\n"
                f"- Theme: {p.get('theme', '-')}\n- Mode: {p.get('mode', '-')}\n"
                f"- Why it suits you: {p.get('why', '-')}\n\n## Starter idea\n\n"
                f"{idea or '_Ask ' + bot_name() + ': hackathon mode for this problem statement._'}\n")

        def write_note():
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(body, encoding="utf-8")
            return True

        if await step("note.write", write_note):
            await emit("file_write", f"note {f.name}", path=str(f))
    elif kind == "task":
        await step("tasks.create", gg.create_task, p["title"], p.get("notes", ""), p.get("due"))
    elif kind == "event":
        await step("calendar.create", gg.create_event, p["summary"], p["start"], p.get("end"),
                   p.get("description", ""))
    elif kind == "draft":
        await step("gmail.draft", gg.create_draft, p["to"], p["subject"], p["body"])
    elif kind == "organize":
        res = await step("files.move", organize.apply, p)
        if res:
            done[-1] = (f"moved {res['moved']} file(s) in {Path(p['folder']).name}"
                        + (f", left {len(res['skipped'])} that changed since the preview"
                           if res["skipped"] else ""))
            await emit("file_write", f"organize: moved {res['moved']} file(s)",
                       path=p["folder"], undo=res["undo"])
    elif kind == "undo_organize":
        res = await step("files.move", organize.undo, p["log"])
        if res:
            done[-1] = f"moved {res['moved_back']} file(s) back" + (
                f", {len(res['skipped'])} could not go back" if res["skipped"] else "")
            await emit("file_write", f"organize undo: moved {res['moved_back']} file(s) back",
                       path=p.get("folder", ""))
    elif kind == recipes.KIND:
        rec = await step("recipes.save", recipes.save, p["prompt"], p.get("tools"), p.get("name"),
                         p.get("title"))
        if rec:
            done[-1] = f"saved recipe {rec['name']} (run it: amrit recipe run {rec['name']})"
            await emit("file_write", f"recipes: saved {rec['name']}", path=str(recipes.path()))
    elif kind == "claude_hooks":
        # path and command are worked out here, never taken from the card
        added = await step("claude.hooks", agent_bridge.install_hooks)
        if added:
            done[-1] = (f"added Claude Code hooks: {', '.join(added)} "
                        "(restart any open Claude Code session)")
            await emit("file_write", "claude: added Amrit's hooks to settings.json",
                       path=str(agent_bridge.claude_settings_path()))
        elif added == []:
            done[-1] = "Claude Code already had Amrit's hooks: nothing changed"
    else:
        failed.append(f"unknown kind {kind}")

    status = "done" if not failed else ("partial" if done else "failed")
    result = "; ".join(done + [f"FAILED {x}" for x in failed])
    return status, result


def parse_date(s: str | None) -> str | None:
    """Normalize many date spellings to YYYY-MM-DD; None if unknown."""
    if not s:
        return None
    s = s.strip()
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y", "%d/%m/%Y",
                "%Y/%m/%d", "%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(s[:30], fmt).date().isoformat()
        except ValueError:
            continue
    m = re.search(r"\d{4}-\d{2}-\d{2}", s)
    return m.group(0) if m else None


_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTH_NAMES = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
          r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_DATE_WORDS = re.compile(
    r"\b(?:(?P<after>day after (?:tomorrow|tmrw))|(?P<tomorrow>tomorrow|tmrw|tmr)"
    r"|(?P<today>today|tonight)"
    r"|in (?P<n>\d{1,3}|a|one|two|three) (?P<unit>day|week)s?"
    r"|(?:(?P<which>next|this|coming|on) )?(?P<wd>(?:mon|tues|wednes|thurs|fri|satur|sun)day)"
    r"|(?P<which2>next|this|coming|on) (?P<wd2>mon|tue|wed|thu|thur|thurs|fri|sat|sun)"
    r"|(?P<d1>\d{1,2})(?:st|nd|rd|th)?(?: of)? (?P<m1>" + _MONTH + r")(?:,? (?P<y1>20\d\d))?"
    r"|(?P<m2>" + _MONTH + r")\.? (?P<d2>\d{1,2})(?:st|nd|rd|th)?(?:,? (?P<y2>20\d\d))?"
    r"|(?P<iso>20\d\d-\d\d-\d\d)"
    r"|(?<![\d/.])(?P<d3>\d{1,2})/(?P<m3>\d{1,2})(?:/(?P<y3>(?:20)?\d\d))?(?![\d/]))\b", re.I)


def find_date(text: str, today: date | None = None) -> str | None:
    """The first date the words name, worked out in code (models get weekdays wrong).
    "friday" and "next friday" are the first Friday after today; "this friday" may be today.
    A day and month without a year is the next time it comes; dd/mm, not mm/dd."""
    today = today or date.today()
    for m in _DATE_WORDS.finditer(text):
        g = m.groupdict()
        try:
            if g["after"]:
                return (today + timedelta(days=2)).isoformat()
            if g["tomorrow"]:
                return (today + timedelta(days=1)).isoformat()
            if g["today"]:
                return today.isoformat()
            if g["n"]:
                n = {"a": 1, "one": 1, "two": 2, "three": 3}.get(g["n"].lower()) or int(g["n"])
                return (today + timedelta(days=n * (7 if g["unit"].lower() == "week" else 1))
                        ).isoformat()
            word = (g["wd"] or g["wd2"] or "").lower()
            if word:
                wd = next(i for i, d in enumerate(_WEEKDAYS) if d.startswith(word[:3]))
                ahead = (wd - today.weekday()) % 7
                if not ahead and (g["which"] or g["which2"] or "").lower() != "this":
                    ahead = 7
                return (today + timedelta(days=ahead)).isoformat()
            if g["iso"]:
                return date.fromisoformat(g["iso"]).isoformat()
            day = int(g["d1"] or g["d2"] or g["d3"])
            month = (int(g["m3"]) if g["m3"]
                     else _MONTH_NAMES.index((g["m1"] or g["m2"]).lower()[:3]) + 1)
            year = g["y1"] or g["y2"] or g["y3"]
            if year:
                return date(int(year) + (2000 if len(year) == 2 else 0), month, day).isoformat()
            d = date(today.year, month, day)
            return (d if d >= today else date(today.year + 1, month, day)).isoformat()
        except ValueError:   # 31/2 and the like
            continue
    return None


def is_future(d: str | None, today: date | None = None) -> bool:
    if not d:
        return True  # unknown deadline: keep, the card says "no date"
    try:
        return date.fromisoformat(d) >= (today or date.today())
    except ValueError:
        return True


def within_days(d: str | None, days: int) -> bool:
    if not d:
        return False
    try:
        return date.fromisoformat(d) <= date.today() + timedelta(days=days)
    except ValueError:
        return False
