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
from amrit import organize, recipes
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
