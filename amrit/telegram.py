"""Phone chat: talk to Amrit through your own Telegram bot.

Rules:
  * Only the paired chat may talk to Amrit. Pairing needs a one-time code from `amrit phone pair`.
  * A reply that used your files or other private data is never sent: you get a notice instead.
  * Nothing is sent or polled in local-only mode.
  * The bot token is part of every Bot API URL, so errors are rebuilt without the URL.

Telegram is not end-to-end encrypted: messages pass through Telegram's servers.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import re
import secrets
import time
from pathlib import Path

import httpx

from amrit import config, jobs, recipes, skills
from amrit.chat_actions import match_title
from amrit.naming import bot_name
from amrit.redact import add_secret, redact

API = "https://api.telegram.org"
POLL_S = 25
CHUNK = 4000
CODE_TTL_S = 600
MAX_TRIES = 5
STRANGER_REPLY_S = 3600
HISTORY = 24
PRIVATE_NOTICE = ("That answer used your private files, so it stays on the laptop. "
                  "Ask me again on the laptop to see it.")
HELP = """Just type to chat.
/new  start a fresh conversation
/inbox  cards waiting for your yes/no
/today  today's morning drop
/focus [minutes]  start a focus timer (default 25)
/stop  stop the timer
/status  is Amrit online
/recipes  your saved recipes
/run <name>  run a recipe
/jobs  your recurring jobs
/every <schedule> <recipe>  e.g. /every weekdays 08:00 morning-check
/pause <id>, /resume <id>  pause or resume a job
/skills  what you're learning, and your streak
/log <minutes> <skill>  e.g. /log 30 rust"""


class TelegramError(RuntimeError):
    """A Bot API call failed. The message never holds the URL or the token."""


class _Redact(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:   # httpx logs request URLs at INFO
        record.msg, record.args = redact(record.getMessage()), ()
        return True


logging.getLogger("httpx").addFilter(_Redact())


class Bot:
    """The few Bot API calls Amrit needs."""

    def __init__(self, token: str, client: httpx.AsyncClient | None = None, blocked=lambda: False):
        add_secret(token)
        self.id = token.split(":", 1)[0]   # the bot's public number, not secret
        self._base = f"{API}/bot{token}/"
        self._http = client or httpx.AsyncClient()
        self._blocked = blocked

    async def close(self) -> None:
        await self._http.aclose()

    async def call(self, method: str, payload: dict, timeout: float = 15):
        if self._blocked():
            raise TelegramError("local-only mode is on")
        try:
            r = await self._http.post(self._base + method, json=payload, timeout=timeout)
            data = r.json()
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as e:
            raise TelegramError(f"{method}: {type(e).__name__}") from None
        if not isinstance(data, dict) or not data.get("ok"):
            why = data.get("description", "") if isinstance(data, dict) else ""
            raise TelegramError(redact(f"{method}: HTTP {r.status_code} {why}")[:200])
        return data.get("result")

    async def get_updates(self, offset: int) -> list[dict]:
        return await self.call("getUpdates", {
            "offset": offset, "timeout": POLL_S,
            "allowed_updates": ["message", "callback_query"]}, timeout=POLL_S + 10) or []

    async def send_message(self, chat_id: int, text: str, buttons: list | None = None) -> None:
        payload = {"chat_id": chat_id, "text": text}
        if buttons:
            payload["reply_markup"] = {"inline_keyboard": buttons}
        await self.call("sendMessage", payload)

    async def typing(self, chat_id: int) -> None:
        await self.call("sendChatAction", {"chat_id": chat_id, "action": "typing"})

    async def answer_callback(self, callback_id: str, text: str) -> None:
        await self.call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})

    async def clear_buttons(self, chat_id: int, message_id: int) -> None:
        await self.call("editMessageReplyMarkup", {
            "chat_id": chat_id, "message_id": message_id,
            "reply_markup": {"inline_keyboard": []}})


def plain(text: str) -> str:
    """Markdown to plain text (messages are sent with no parse_mode)."""
    text = re.sub(r"^```.*$\n?", "", text, flags=re.M)
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.M)
    text = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)", r"\1 (\2)", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"(?<!\w)__(.+?)__(?!\w)", r"\1", text)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    return text.strip()


def chunks(text: str, size: int = CHUNK) -> list[str]:
    out = []
    while len(text) > size:
        cut = text.rfind("\n", size // 2, size)
        cut = cut if cut > 0 else size
        out.append(text[:cut])
        text = text[cut:].lstrip("\n")
    return out + [text] if text else out


# ---- state: paired chat and update offset (~/.amrit/telegram.json) --------------

def state_path() -> Path:
    return config.home() / "telegram.json"


def load_state() -> dict:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


class PhoneChat:
    """Handles updates from the bot for one daemon."""

    def __init__(self, daemon, bot: Bot, lock_down=lambda path: None):
        self.d = daemon
        self.bot = bot
        self._lock_down = lock_down       # makes the state file owner-only
        self.state = load_state()
        if self.state.get("bot") != bot.id:   # another bot numbers its updates differently
            self.state.update(bot=bot.id, offset=0)
        self._code: str | None = None
        self._code_until = 0.0
        self._tries = 0
        self._strangers: dict[int, float] = {}
        self.history: list[dict] = []
        self._turn = asyncio.Lock()       # one chat turn at a time, in the order sent

    @property
    def chat_id(self) -> int | None:
        return self.state.get("chat_id")

    def _save(self) -> None:
        new = not state_path().exists()
        state_path().write_text(json.dumps(self.state), encoding="utf-8")
        if new:
            self._lock_down(state_path())

    # ---- pairing -------------------------------------------------------

    def new_code(self) -> str:
        self._code = f"{secrets.randbelow(10 ** 6):06d}"
        self._code_until = time.time() + CODE_TTL_S
        self._tries = 0
        add_secret(self._code)   # keep it out of the logs
        return self._code

    def unpair(self) -> None:
        self.state.pop("chat_id", None)
        self._code = None
        self.history = []
        self._save()

    async def _pair(self, chat: int, given: str) -> bool:
        """True when the message was answered."""
        if not self._code or time.time() > self._code_until:
            self._code = None
            return False
        if hmac.compare_digest(given.encode(), self._code.encode()):
            self._code = None
            self.state["chat_id"] = chat
            self.history = []
            self._save()
            self.d.log.emit("system", "phone chat paired", trigger="phone")
            await self.say(f"Paired. I'm {bot_name()}.\n\n{HELP}", chat)
            return True
        self._tries += 1
        if self._tries >= MAX_TRIES:
            self._code = None
            self.d.log.emit("system", "phone pairing cancelled: too many wrong codes", ok=False)
            await self.say("Too many wrong codes. Run: amrit phone pair", chat)
        else:
            await self.say("Wrong code.", chat)
        return True

    # ---- updates -------------------------------------------------------

    async def poll_once(self) -> int:
        updates = await self.bot.get_updates(self.state.get("offset", 0))
        if self.d.router.privacy:   # switched on while waiting: leave them for later
            return 0
        for u in updates:
            self.state["offset"] = u["update_id"] + 1
            self._save()            # first: a command must never run twice
            self.d._spawn(self.handle(u))
        return len(updates)

    async def handle(self, update: dict) -> None:
        if self.d.router.privacy:
            return
        try:
            if "callback_query" in update:
                await self._callback(update["callback_query"])
            elif "message" in update:
                await self._message(update["message"])
        except Exception as e:
            self.d.log.emit("error", f"phone chat: {type(e).__name__}: {str(e)[:160]}", ok=False)

    async def _message(self, msg: dict) -> None:
        info = msg.get("chat") or {}
        chat, text = info.get("id"), str(msg.get("text") or "").strip()
        if chat is None or info.get("type") != "private":   # never groups or channels
            return
        cmd, _, arg = text.partition(" ")
        cmd = cmd.lower().split("@")[0] if cmd.startswith("/") else ""
        if cmd == "/pair" and await self._pair(chat, arg.strip()):
            return
        if chat != self.chat_id:
            now = time.time()
            if now - self._strangers.get(chat, 0) >= STRANGER_REPLY_S:
                if len(self._strangers) >= 1000:
                    self._strangers.clear()
                self._strangers[chat] = now
                await self.say("This bot is private.", chat)
            return
        if not text:
            await self.say("I can only read text messages.")
        elif not cmd:
            async with self._turn:
                await self._chat(text)
        elif cmd != "/pair":
            await self._command(cmd, arg.strip(), text)

    async def _command(self, cmd: str, arg: str, text: str) -> None:
        d = self.d
        d.log.emit("user_input", f'"{text[:80]}"', trigger="phone")
        if cmd in ("/help", "/start"):
            await self.say(HELP)
        elif cmd == "/new":
            async with self._turn:
                self.history = []
            await self.say("Fresh conversation.")
        elif cmd == "/inbox":
            cards = d.approvals.list("pending", 5)
            if not cards:
                await self.say("Nothing waiting for you.")
                return
            await self.say(f"{d.approvals.pending_count()} card(s) waiting:")
            for c in cards:
                await self._send_card(c)
        elif cmd == "/today":
            from amrit import morning

            drop = morning.load()
            await self.say(plain(drop["text"]) if drop else "No morning drop yet today.")
        elif cmd == "/focus":
            try:
                t = d.start_timer(float(arg or 25), "Focus", True, "phone")
            except ValueError:
                await self.say("Use /focus 25 (1 to 600 minutes).")
                return
            await self.say(f"Focus on for {t['minutes']:g} minutes. /stop ends it.")
        elif cmd == "/stop":
            running = d.timer is not None
            d._end_timer(completed=False)
            await self.say("Timer stopped." if running else "No timer running.")
        elif cmd == "/status":
            await self.say(f"{bot_name()} is online.\nLocal-only: off\n"
                           f"Cards waiting: {d.approvals.pending_count()}"
                           + ("\nFocus is on." if d.focus_on else ""))
        elif cmd == "/recipes":
            saved = recipes.list_all()
            more = f"\n…and {len(saved) - 15} more" if len(saved) > 15 else ""
            await self.say("\n".join(f"{r['name']}  {r['title']}" for r in saved[:15]) + more
                           if saved else "No recipes saved yet.")
        elif cmd == "/run":
            rec = recipes.get(arg)
            if rec is None:
                await self.say("Use /run <name>. /recipes lists them.")
                return
            async with self._turn:
                await self._chat(rec["prompt"], rec["name"])
        elif cmd == "/jobs":
            lines = []
            for j in jobs.list_all():
                when = ("paused" if j["paused"] else
                        "next " + time.strftime("%a %d %b %H:%M", time.localtime(j["next_run"])))
                lines.append(f"#{j['id']} {j['title']}: {jobs.describe(j['schedule'])}, {when}")
            await self.say("\n".join(lines) if lines else
                           "No jobs yet. Try: /every weekdays 08:00 <recipe>")
        elif cmd == "/every":
            parts = arg.rsplit(None, 1)
            if len(parts) != 2:
                await self.say("Use /every <schedule> <recipe>, e.g. "
                               "/every weekdays 08:00 morning-check. /recipes lists them.")
                return
            try:   # recipe names only: no free prompts from the phone
                job = jobs.add("every " + parts[0] if re.fullmatch(r"\d+[mh]", parts[0])
                               else parts[0], recipe=parts[1])
            except ValueError as e:
                await self.say(str(e))
                return
            d.log.emit("file_write", f"jobs: added #{job['id']}", trigger="phone")
            await self.say(f"Job #{job['id']} saved: {job['title']}, "
                           f"{jobs.describe(job['schedule'])}.")
        elif cmd in ("/pause", "/resume"):
            job = jobs.set_paused(arg, cmd == "/pause")
            if job is None:
                await self.say(f"Use {cmd} <id>. /jobs lists them.")
                return
            d.log.emit("file_write", f"jobs: {cmd[1:]}d #{job['id']}", trigger="phone")
            await self.say(f"{'Paused' if cmd == '/pause' else 'Resumed'} job #{job['id']}.")
        elif cmd == "/skills":
            view = skills.overview()
            if not view["skills"]:
                await self.say("No skills yet. Say: add skill Docker")
                return
            streak = view["stats"]["streak"]
            today = "today done" if streak["today_done"] else "nothing yet today"
            await self.say("\n".join(
                [f"🔥 Streak: {streak['current']} day(s), best {streak['best']} ({today})"]
                + [f"{s['name']} ({s['status']}): {s['label']}"
                   + (f" · streak {s['streak']}" if s["streak"] else "")
                   for s in view["skills"]]))
        elif cmd == "/log":
            m = re.fullmatch(r"(\d{1,4})\s*(?:m|mins?|minutes?)?\s+(.+)", arg, re.I)
            if not m:
                await self.say("Use /log <minutes> <skill>, e.g. /log 30 rust")
                return
            all_skills = skills.load()["skills"]
            query = m.group(2).strip()
            hits = ([s for s in all_skills if s["name"].casefold() == query.casefold()]
                    or match_title(query, all_skills, "name"))
            if len(hits) != 1:
                await self.say(("Several skills match: " if hits else "No skill matches. Yours: ")
                               + (", ".join(s["name"] for s in (hits or all_skills)) or "none"))
                return
            try:
                s = d.log_skill_time(hits[0]["id"], int(m.group(1)), trigger="phone")
            except skills.SkillError as e:
                await self.say(str(e))
                return
            await self.say(f"+{m.group(1)} min {s['name']}. {skills.duration(s['minutes']['today'])} "
                           f"today, streak {skills.overview()['stats']['streak']['current']}.")
        else:
            await self.say("I don't know that command. /help")

    # ---- chat ----------------------------------------------------------

    async def _typing(self, chat: int) -> None:
        while True:
            try:
                await self.bot.typing(chat)
            except TelegramError:
                pass
            await asyncio.sleep(4)

    async def _chat(self, text: str, recipe: str | None = None) -> None:
        """One chat turn. With `recipe`, run that recipe: a fresh conversation that leaves
        the phone history alone and is never offered as a new recipe."""
        chat = self.chat_id
        messages = self.history[-HISTORY:] + [{"role": "user", "content": text}]
        result: dict = {}
        turn = recipes.Turn()

        async def send(msg: dict) -> None:
            turn.see(msg)
            if msg.get("type") in ("done", "error"):
                result.update(msg)

        typing = asyncio.create_task(self._typing(chat))
        try:
            if recipe:
                await self.d.run_recipe(recipe, send, "phone")
            else:
                await self.d.agent.chat(messages, "phone", send)
        except Exception as e:
            result.update(type="error", message=type(e).__name__)
            self.d.log.emit("error", f"phone chat: {type(e).__name__}: {str(e)[:160]}", ok=False)
        finally:
            typing.cancel()
        if chat != self.chat_id:   # unpaired or re-paired while thinking
            return
        if result.get("type") != "done":
            await self.say(f"That didn't work: {result.get('message', 'no answer')}"[:500])
            return
        if result.get("private") or result.get("sensitive"):
            # not kept in the phone conversation either, so later turns aren't tied to it
            self.d.log.emit("system", "phone: private answer kept on the laptop",
                            run_id=result.get("run_id"), trigger="phone")
            await self.say(PRIVATE_NOTICE)
            return
        if not recipe:
            self.history = (messages
                            + [{"role": "assistant", "content": result["text"]}])[-HISTORY:]
        await self.say(plain(result["text"]) or "(empty answer)")
        if not recipe:   # after the answer, so the card arrives below it
            self.d.offer_recipe(text, turn)

    async def say(self, text: str, chat: int | None = None) -> None:
        chat = self.chat_id if chat is None else chat
        if chat is None:
            return
        for part in chunks(redact(text)):
            await self.bot.send_message(chat, part)

    # ---- approval cards ------------------------------------------------

    async def _send_card(self, card: dict) -> None:
        p = card["payload"]
        lines = [f"📋 {card['title']}", p.get("why") or p.get("theme") or ""]
        if p.get("deadline"):
            lines.append(f"Deadline {p['deadline']}")
        if p.get("url"):
            lines.append(str(p["url"]))
        buttons = [[{"text": "✅ Yes", "callback_data": f"y:{card['id']}:{card['nonce']}"},
                    {"text": "❌ No", "callback_data": f"n:{card['id']}:{card['nonce']}"}]]
        await self.bot.send_message(self.chat_id, redact("\n".join(x for x in lines if x))[:CHUNK],
                                    buttons)

    async def push_card(self, card_id: int) -> None:
        card = self.d.approvals.get(card_id)
        if (self.chat_id is None or self.d.router.privacy or not card
                or card["status"] != "pending"):
            return
        if self.d.focus_on:
            self.d.log.emit("notify", f"muted during focus: card #{card_id}")
            return
        try:
            await self._send_card(card)
            self.d.log.emit("notify", f"phone chat: card #{card_id}", channel="telegram")
        except TelegramError as e:
            self.d.log.emit("notify", f"phone chat card failed: {e}", ok=False)

    async def _callback(self, q: dict) -> None:
        msg = q.get("message") or {}
        chat = (msg.get("chat") or {}).get("id")
        if chat is None or chat != self.chat_id or (q.get("from") or {}).get("id") != chat:
            return
        m = re.fullmatch(r"([yn]):(\d{1,12}):([A-Za-z0-9_-]{6,})", str(q.get("data") or ""))
        if not m:
            return
        yes, cid = m.group(1) == "y", int(m.group(2))
        card = self.d.approvals.get(cid)
        if not card or not hmac.compare_digest(card["nonce"].encode(), m.group(3).encode()):
            return
        try:
            res = await self.d.decide(cid, yes, "phone")
            answer = ("Skipped" if not yes else
                      "Failed. Check the laptop." if res.get("status") == "failed" else "Done")
        except ValueError:
            answer = "Already handled"
        for step in (self.bot.answer_callback(q["id"], answer),
                     self.bot.clear_buttons(chat, msg.get("message_id"))):
            try:
                await step
            except TelegramError as e:   # e.g. the tap is too old to answer
                self.d.log.emit("system", f"phone chat: {e}", ok=False)
