"""Actions on Amrit itself, asked for in chat: "turn on focus mode", "pause job 2", "approve
card 30", "next track".

Only Amrit's own controls are here, so nothing needs a card: answering a card is the user's
own Yes, and it goes through the daemon's normal decide path. A rule check picks out
action-like messages, one quick-model call turns such a message into one action from a fixed
list, and plain code checks it against what the user really typed before anything runs.
The model never sees anything but that one message (plus recipe names).
"""

from __future__ import annotations

import re

from amrit import jobs, recipes

DECK_KEYS = ("play_pause", "next_track", "prev_track", "vol_up", "vol_down", "mute", "lock")
ACTIONS = ("timer_start", "timer_stop", "local_only", "recipe_run", "job_add", "job_pause",
           "job_resume", "job_delete", "card_answer", "deck")
# only a person at a keyboard, mic or their own phone: never a recipe, job or schedule
INTERACTIVE = frozenset({"you", "voice", "robot", "phone", "app"})
# what the phone app's own protocol can't do, chat from it can't either
APP_BLOCKED = frozenset({"local_only", "job_add", "job_delete"})

PROMPT = """The user is talking to their laptop assistant. Decide if the message is a command
to do ONE of these actions now. Return ONLY JSON: {{"action": str, "args": {{...}}}}
- "timer_start": {{"minutes": number, "label": str, "focus": bool}} (focus mode or a timer)
- "timer_stop": {{}}
- "local_only": {{"on": bool}}
- "recipe_run": {{"name": str}} (run a saved recipe now)
- "job_add": {{"schedule": "daily 08:00" | "weekdays 08:00" | "mon,fri 18:00" | "every 2h", "recipe": str}}
- "job_pause" / "job_resume" / "job_delete": {{"job": job number or name}}
- "card_answer": {{"card": card number or the title words the user typed, "yes": bool}}
- "deck": {{"key": {keys}}} (media, volume, lock the laptop)
- "none": {{}} for questions, explanations, reminders, tasks, calendar and everything else
Saved recipes: {recipes}"""

_POLITE = r"^\W*(?:(?:hey|hi|ok(?:ay)?|amrit|please|pls|now|can you|could you|will you)\W+)*"
ACTION_LIKE = re.compile(
    r"\b(turn|switch)\b.{0,40}\b(on|off|up|down)\b"
    r"|\b(start|stop|end|cancel|set|enable|disable|begin)\b.{0,40}\b(focus|timer|pomodoro|local)"
    r"|\bfocus (mode|for|on|off)\b|\blocal[- ]only (mode )?(on|off)\b|\bgo local\b"
    r"|" + _POLITE + r"(run|play|pause|resume|skip|mute|unmute|lock|schedule|approve|accept|"
    r"reject|decline|next|previous|focus|timer)\b"
    r"|\b(run|schedule|pause|resume|delete|remove|cancel)\b.{0,60}\b(recipes?|jobs?)\b"
    r"|\b(add|create|make|new)\b.{0,30}\bjob\b"
    r"|\b(every|daily|weekdays|weekends)\b.{0,60}\brecipe\b|\brecipe\b.{0,60}\b(every|daily)\b"
    r"|\b(approve|accept|reject|decline)\b.{0,60}\b(card|#\d)|\bsay (yes|no) to\b"
    r"|\bmark\b.{0,80}\b(yes|no)\b|" + _POLITE + r"(yes|no) (to|for) (card|#)"
    r"|\b(next|previous|prev) (track|song)\b|\bvolume\b|\block (my|the|this) (laptop|screen|pc|computer)\b",
    re.I)
_NOT_A_COMMAND = re.compile(
    _POLITE + r"(how|what|why|when|where|which|who|is|are|does|do|did|should|would|explain|"
    r"tell me|remind me|(add|create|make|set up|set)( me)?( a| an)?( new)? (google )?"
    r"(task|to-?do|reminder|event)|new task)\b|\b(don'?t|do not|never|not yet)\b", re.I)


def looks_like_action(text: str) -> bool:
    return (len(text) <= 300 and bool(ACTION_LIKE.search(text))
            and not _NOT_A_COMMAND.search(text))


def prompt() -> str:
    names = ", ".join(r["name"] for r in recipes.list_all()) or "none"
    return PROMPT.format(keys=" | ".join(f'"{k}"' for k in DECK_KEYS), recipes=names)


# ---- reading what the user typed (beats the model when they disagree) ---------

_WORDS = re.compile(r"[a-z0-9]+")


def _tokens(s: str) -> list[str]:
    return _WORDS.findall(str(s).lower())


def minutes_in(text: str) -> float | None:
    t = text.lower()
    found = re.findall(r"(\d+(?:\.\d+)?)\s*-?\s*(hours?|hrs?|h|minutes?|mins?|m)\b", t)
    if found:
        return sum(float(n) * (60 if u.startswith("h") else 1) for n, u in found)
    if re.search(r"\bhalf an? hour\b", t):
        return 30
    return 60 if re.search(r"\ban hour\b", t) else None


def schedule_in(text: str) -> str | None:
    """"every weekday at 8am" -> "weekdays 08:00"; None if the words don't say both."""
    t = text.lower()
    m = re.search(r"\bevery (\d+)\s*(minutes?|mins?|m|hours?|hrs?|h)\b", t)
    if m:
        return f"every {m.group(1)}{m.group(2)[0]}"
    if re.search(r"\bweekdays?\b", t):
        days = "weekdays"
    elif re.search(r"\bweekends?\b", t):
        days = "weekends"
    elif re.search(r"\b(daily|every ?day|each day|every (morning|evening|night))\b", t):
        days = "daily"
    else:
        found = re.findall(r"\b(mon|tue|wed|thu|fri|sat|sun)(?:day|sday|nesday|rsday|urday|s)?s?\b", t)
        days = ",".join(dict.fromkeys(found))
    at = (re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", t)
          or re.search(r"\bat (\d{1,2})(?::(\d{2}))?()\b", t)
          or re.search(r"\b(\d{1,2}):(\d{2})()\b", t))
    if not days or not at:
        return None
    hour, minute, half = int(at.group(1)), int(at.group(2) or 0), at.group(3)
    if half:
        hour = hour % 12 + (12 if half == "pm" else 0)
    return f"{days} {hour:02d}:{minute:02d}"


def polarity(text: str) -> bool | None:
    """Yes or No as typed; None when the message says neither or both."""
    yes = bool(re.search(r"\b(approve|accept|yes)\b", text, re.I))
    no = bool(re.search(r"\b(reject|decline|deny|dismiss|no)\b", text, re.I))
    return None if yes == no else yes


def validate(obj, text: str) -> tuple[str, dict] | None:
    """(action, args) from the model's JSON, or None. Strict: anything odd is "none"."""
    if not isinstance(obj, dict) or obj.get("action") not in ACTIONS:
        return None
    action, args = obj["action"], obj.get("args") or {}
    if not isinstance(args, dict):
        return None
    if action == "timer_start":
        focus = True if re.search(r"\bfocus\b", text, re.I) else (
            False if re.search(r"\btimer\b", text, re.I) else args.get("focus") is not False)
        mins = minutes_in(text) or args.get("minutes") or 25
        if isinstance(mins, bool) or not isinstance(mins, (int, float)) or not 0 < mins <= 600:
            return None
        label = args.get("label") if isinstance(args.get("label"), str) else ""
        return action, {"minutes": mins, "label": label[:120] or ("Focus" if focus else "Timer"),
                        "focus": focus}
    if action == "timer_stop":
        return action, {}
    if action == "local_only":
        if re.search(r"\b(off|disable|leave|exit|stop|end)\b", text, re.I):
            return action, {"on": False}
        if re.search(r"\b(on|enable|start|go)\b", text, re.I):
            return action, {"on": True}
        return None
    if action == "recipe_run":
        name = args.get("name")
        return (action, {"name": name}) if isinstance(name, str) and name.strip() else None
    if action == "job_add":
        schedule = schedule_in(text) or args.get("schedule")
        name = args.get("recipe")
        if not isinstance(schedule, str) or not isinstance(name, str):
            return None
        return action, {"schedule": schedule, "recipe": name}
    if action in ("job_pause", "job_resume", "job_delete"):
        verb = {"job_pause": r"pause|stop", "job_resume": r"resume|unpause|restart",
                "job_delete": r"delete|remove|cancel"}[action]
        job = args.get("job")
        if (isinstance(job, bool) or not isinstance(job, (int, str)) or not str(job).strip()
                or not re.search(rf"\b({verb})\b", text, re.I)):
            return None
        return action, {"job": str(job), "text": text}
    if action == "card_answer":
        card = args.get("card")
        if isinstance(card, bool) or not isinstance(card, (int, str)) or not str(card).strip():
            return None
        yes = polarity(text)
        if yes is None or args.get("yes") is not yes:
            return None
        return action, {"card": str(card), "yes": yes, "text": text}
    key = args.get("key")
    return (action, {"key": key}) if key in DECK_KEYS else None


# ---- matching names -------------------------------------------------------

_FILLER = {"the", "a", "an", "my", "card", "cards", "job", "jobs", "recipe", "hackathon", "one"}


def match_title(query: str, items: list[dict], *fields: str) -> list[dict]:
    want = [w for w in _tokens(query) if w not in _FILLER]
    if not want:
        return []
    squashed = "".join(want)
    out = []
    for it in items:
        for f in fields:
            words = _tokens(it.get(f) or "")
            if words and (set(want) <= set(words) or (len(squashed) > 4 and squashed in "".join(words))):
                out.append(it)
                break
    return out


def _number(query: str, text: str, noun: str) -> int | None:
    """A card/job number, only if the user typed it."""
    typed = re.search(rf"(?:\b{noun}\s*(?:number\s*|no\.?\s*)?#?|#)\s*(\d+)\b", text, re.I)
    if typed:
        return int(typed.group(1))
    q = str(query).strip().lstrip("#")
    return int(q) if q.isdigit() and re.search(rf"\b{q}\b", text) else None


# ---- doing it --------------------------------------------------------------

def _res(ok: bool, text: str, **more) -> dict:
    """`text` is Amrit's own words. `data` holds names that may come from the web or mail."""
    return {"ok": ok, "text": text, **more}


def _find_recipe(name: str) -> dict | None:
    found = recipes.get(name)
    if found:
        return found
    hits = match_title(name, recipes.list_all(), "name", "title")
    return hits[0] if len(hits) == 1 else None


def _no_recipe(name: str) -> dict:
    names = ", ".join(r["name"] for r in recipes.list_all()) or "none yet"
    return _res(False, "No single saved recipe matches that name.",
                data=f"asked for: {name[:60]}; saved recipes: {names}")


async def execute(daemon, action: str, args: dict, by: str) -> dict:
    """Run one validated action. Never raises for a normal refusal."""
    if by == "app" and action in APP_BLOCKED:
        return _res(False, "That can only be changed on the laptop, not from the phone app.")
    if by == "voice" and action == "card_answer":
        # a misheard number could approve the wrong card (and a Yes can create real events)
        return _res(False, "I won't answer cards from voice, in case I misheard. Say Yes or No "
                           "in the Inbox tab, with amrit inbox, or on your phone.")
    if action == "timer_start":
        t = daemon.start_timer(args["minutes"], args["label"], args["focus"], by=by)
        kind = "Focus mode" if args["focus"] else "Timer"
        return _res(True, f"{kind} started for {args['minutes']:g} minutes"
                    + (" (pushes are muted until it ends)." if args["focus"] else "."),
                    data=f"label: {t['label']}")
    if action == "timer_stop":
        if not daemon.timer_state():
            return _res(False, "No timer or focus session is running.")
        daemon._end_timer(completed=False)
        return _res(True, "The timer / focus session is stopped.")
    if action == "local_only":
        daemon.router.set_privacy(args["on"])
        daemon.files.enabled = daemon.router.local_on
        now = daemon.router.privacy
        daemon.log.emit("system", f"privacy mode {'ON: local only' if now else 'off'}",
                        trigger=by)
        if now != args["on"]:
            return _res(False, "Local-only mode is forced on in config.toml, so it stays on.")
        return _res(True, f"Local-only mode is now {'ON' if now else 'off'}.")
    if action == "recipe_run":
        rec = _find_recipe(args["name"])
        if rec is None:
            return _no_recipe(args["name"])
        recipes.record_run(rec["name"])
        return _res(True, "Running the recipe.", run_prompt=rec["prompt"], name=rec["name"])
    if action == "job_add":
        rec = _find_recipe(args["recipe"])
        if rec is None:
            return _no_recipe(args["recipe"])
        try:
            job = jobs.add(args["schedule"], recipe=rec["name"])
        except ValueError as e:
            return _res(False, "The job was not created.", data=str(e))
        daemon.log.emit("file_write", f"jobs: added #{job['id']}", trigger=by)
        off = "" if daemon.cfg.jobs_enabled else " Jobs are switched off in [jobs], so it won't run yet."
        return _res(True, f"Created recurring job #{job['id']}: {jobs.describe(job['schedule'])}.{off}",
                    data=f"recipe: {rec['name']}")
    if action.startswith("job_"):
        return _job(daemon, action, args, by)
    if action == "card_answer":
        return await _card(daemon, args, by)
    try:
        await daemon.deck.run(args["key"], False, source=f"chat ({by})")
    except (ValueError, OSError) as e:
        return _res(False, f"The key was not sent: {e}")
    said = {"play_pause": "Sent the play/pause key.", "next_track": "Skipped to the next track.",
            "prev_track": "Went to the previous track.", "vol_up": "Turned the volume up a step.",
            "vol_down": "Turned the volume down a step.", "mute": "Toggled mute.",
            "lock": "Locked the laptop."}
    return _res(True, said[args["key"]])


def _job(daemon, action: str, args: dict, by: str) -> dict:
    all_jobs = jobs.list_all()
    n = _number(args["job"], args["text"], "job")
    if n is not None:
        hits = [j for j in all_jobs if j["id"] == n]
    else:
        hits = match_title(args["job"], all_jobs, "title", "recipe")
    listing = "; ".join(f"#{j['id']} {j['title']} ({jobs.describe(j['schedule'])})"
                        for j in (hits or all_jobs)[:10]) or "no jobs"
    if len(hits) != 1:
        return _res(False, "Several jobs match: ask which number." if hits else "No job matches.",
                    data=listing)
    job = hits[0]
    if action == "job_delete":
        jobs.delete(job["id"])
    else:
        jobs.set_paused(job["id"], action == "job_pause")
    verb = {"job_pause": "paused", "job_resume": "resumed", "job_delete": "removed"}[action]
    daemon.log.emit("file_write", f"jobs: {verb} #{job['id']}", trigger=by)
    return _res(True, f"Job #{job['id']} is {verb}.", data=listing)


def _card_line(c: dict) -> str:
    d = (c.get("payload") or {}).get("deadline")
    return f"#{c['id']} [{c['kind']}] {c['title']}" + (f" (deadline {d})" if d else "")


async def _card(daemon, args: dict, by: str) -> dict:
    pending = daemon.approvals.list("pending", 500)
    n = _number(args["card"], args["text"], "card")
    if n is not None:
        card = daemon.approvals.get(n)
        hits = [card] if card and card["status"] == "pending" else []
        if not hits:
            return _res(False, f"Card #{n} is not waiting for an answer"
                        + (f" (it is {card['status']})." if card else " (no such card)."))
    else:
        # the title words must be the user's own, not the model's guess
        if not set(_tokens(args["card"])) <= set(_tokens(args["text"])):
            return _res(False, "No card was answered: say its number.")
        hits = match_title(args["card"], pending, "title")
    private = any(c["kind"] in ("organize", "undo_organize") for c in hits)
    if len(hits) != 1:
        if not hits:
            return _res(False, "No waiting card matches, so nothing was answered. Ask for its number.")
        return _res(False, "Several cards match, so nothing was answered: list them and ask which "
                    "number.", data="\n".join(_card_line(c) for c in hits[:10]), private=private)
    try:
        res = await daemon.decide(hits[0]["id"], args["yes"], by)
    except ValueError as e:
        return _res(False, f"Card #{hits[0]['id']} was not answered: {e}")
    status = res.get("status", "")
    said = f"Card #{hits[0]['id']} answered {'YES' if args['yes'] else 'NO'}; result: {status}."
    return _res(status != "failed", said, private=private,
                data=_card_line(hits[0]) + (f"\n{res['result']}" if res.get("result") else ""))
