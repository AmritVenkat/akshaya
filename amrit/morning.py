"""The Morning Drop: one push every morning with
  🏆 new hackathons (Devpost + Unstop, software-only, ranked by how many joined + prize)
  📰 tech news (Hacker News, picked and explained for your topics)
  💡 insights only your own data can give (streak, quiet repos, old cards, steps, deadlines)
  📅 today (events, tasks due)

Hackathons and news are public data. Insights and today use your accounts, so they are
made by plain rules on this laptop and never go into a cloud prompt.
Each drop is saved to ~/.amrit/morning/YYYY-MM-DD.json for the window.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date, datetime
from typing import Awaitable, Callable

from amrit import config, feeds, skills
from amrit.approvals import Approvals, dedupe_key
from amrit.hub import ConnectorError, Hub
from amrit.llm import ModelError
from amrit.untrusted import attr, esc

Emit = Callable[..., Awaitable[None]]
SECTIONS = ("hackathons", "news", "insights", "today")

NEWS_PROMPT = """You pick the morning tech news for one person who cares about: {topics}.
From the stories in <data>, choose the {n} most important or useful for them (big launches,
new models and tools, things a student developer should know). For each, one line:
"• <short headline> — <why it matters to them, max 15 words>" and on the next line "  <url>".
Copy URLs exactly. Use only the stories given; never add news that isn't there.
Plain text, no intro, no closing line."""


def drop_path(day: date | None = None):
    d = config.home() / "morning"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{(day or date.today()).isoformat()}.json"


def load(day: date | None = None) -> dict | None:
    p = drop_path(day)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    except ValueError:
        return None


class Morning:
    def __init__(self, cfg: config.Config, router, hub: Hub, approvals: Approvals):
        self.cfg = cfg
        self.router = router
        self.hub = hub
        self.approvals = approvals

    # ---- sections -------------------------------------------------------------------

    async def hackathons(self, emit: Emit) -> dict:
        await emit("tool_call", "feeds.hackathons  devpost + unstop", tool="feeds.hackathons")
        errors: list = []
        hs = await asyncio.to_thread(feeds.hackathons, None, errors)
        await emit("tool_result", f"{len(hs)} open software hackathons"
                   + (f" ({'; '.join(errors)} failed)" if errors else ""),
                   tool="feeds.hackathons", ok=not errors or bool(hs))
        n = max(1, self.cfg.hackathon_count)
        fresh = [h for h in hs if not self.approvals.exists(dedupe_key("hackathon", _key(h["name"])))]
        top = (fresh or hs)[:n]
        cards = []
        if self.cfg.hackathon_cards:
            for h in fresh[:n]:
                cid = self.approvals.add(
                    "hackathon", h["name"][:120],
                    {"deadline": h["deadline"], "theme": h["theme"], "url": h["url"],
                     "mode": h["mode"], "location": h["location"], "prize": h["prize"],
                     "why": f"{h['registrations']:,} joined on {h['source'].capitalize()}, "
                            f"{h['days_left']} days left" + (f", {h['prize']}" if h["prize"] else ""),
                     "source": h["source"]},
                    dedupe=dedupe_key("hackathon", _key(h["name"])), score=min(10, h["score"]))
                if cid:
                    cards.append(cid)
        return {"top": top, "new": len(fresh), "cards": cards, "countdown": self.countdown()}

    def countdown(self, today: date | None = None) -> list[dict]:
        """Hackathons you said Yes to, with days left."""
        today = today or date.today()
        out = []
        for c in self.approvals.list(None, 200):
            if c["kind"] != "hackathon" or c["status"] not in ("done", "partial", "approved"):
                continue
            try:
                left = (date.fromisoformat(str(c["payload"].get("deadline"))[:10]) - today).days
            except ValueError:
                continue
            if 0 <= left <= 60:
                out.append({"name": c["title"], "days_left": left, "url": c["payload"].get("url")})
        return sorted(out, key=lambda x: x["days_left"])[:5]

    async def news(self, emit: Emit) -> dict:
        await emit("tool_call", "feeds.hacker_news  top stories", tool="feeds.news")
        try:
            stories = await asyncio.to_thread(feeds.hacker_news, 20)
        except Exception as e:
            await emit("tool_result", f"news failed: {type(e).__name__}", tool="feeds.news", ok=False)
            return {"items": [], "text": ""}
        await emit("tool_result", f"{len(stories)} stories", tool="feeds.news")
        n = max(1, self.cfg.news_count)
        text = ""
        if stories and not self.router.privacy:
            msgs = [{"role": "system", "content": NEWS_PROMPT.replace(
                        "{topics}", ", ".join(self.cfg.news_topics)).replace("{n}", str(n))},
                    {"role": "user", "content": "\n".join(
                        f'<data source="news" url="{attr(s["url"])}" points="{s["points"]}">'
                        f'{esc(s["title"])}</data>' for s in stories)}]
            try:
                text = "".join([p async for p in self.router.stream("quick", msgs, emit)]).strip()
            except ModelError:
                text = ""
            known = {s["url"] for s in stories}
            if text and not any(u in text for u in known):  # model made up links: don't trust it
                text = ""
        if not text:
            text = "\n".join(feeds.news_lines(stories, n))
        return {"items": stories[:n], "text": text}

    async def insights(self, emit: Emit, today: date | None = None) -> list[str]:
        """Plain rules over your own data. Nothing here goes to a cloud model."""
        today = today or date.today()
        out: list[str] = []

        async def safe(coro):
            try:
                return await coro
            except ConnectorError:
                return None

        leet, git, tasks, cal = await asyncio.gather(
            safe(self.hub.leetcode(emit)), safe(self.hub.github(emit)),
            safe(self.hub.tasks(emit)), safe(self.hub.calendar(3, emit)))
        health = None
        if not self.router.privacy:
            health = await safe(self.hub.health(7, emit))

        if leet:
            p, pick = leet
            if p.get("streak", 0) == 0:
                out.append("🧩 LeetCode streak is at 0: one easy problem today restarts it.")
            elif p.get("streak", 0) >= 3:
                out.append(f"🧩 {p['streak']}-day LeetCode streak: keep it alive today.")
            if pick:
                out.append(f"🧩 Suggested problem: {pick['title']} ({pick['difficulty']}, "
                           f"{pick['topic']}) {pick['url']}")
        if git:
            now = datetime.now().timestamp()
            quiet = sorted(((int((now - r["pushed_t"]) // 86400), r["name"].split("/")[-1])
                            for r in git.get("repos", []) if r.get("pushed_t")
                            and not r["name"].split("/")[-1].startswith(".")), reverse=False)
            mid = [(d, n) for d, n in quiet if 7 <= d <= 30]
            if mid:
                d, n = mid[0]
                out.append(f"💤 No commits to {n} in {d} days.")
            if git.get("failing_ci"):
                out.append("🔴 CI failing on: " + ", ".join(x.split("/")[-1] for x in git["failing_ci"][:3]))
            if git.get("review_requests"):
                out.append(f"👀 {len(git['review_requests'])} pull request(s) wait for your review.")
        if tasks:
            iso = today.isoformat()
            late = [t["title"] for t in tasks if t.get("due") and t["due"][:10] < iso]
            if late:
                out.append(f"⏰ {len(late)} overdue task(s): " + ", ".join(late[:3]))
        if cal:
            busy: dict[str, int] = {}
            for e in cal:
                busy[str(e.get("start", ""))[:10]] = busy.get(str(e.get("start", ""))[:10], 0) + 1
            heavy = [d for d, k in busy.items() if k >= 3 and d > today.isoformat()]
            if heavy:
                out.append(f"📅 {busy[heavy[0]]} events on {heavy[0][5:]}: get ahead today.")
        old = [c for c in self.approvals.list("pending", 200)
               if datetime.now().timestamp() - float(c.get("created") or 0) >= 5 * 86400]
        if old:
            out.append(f"📋 {len(old)} Inbox card(s) waiting 5+ days: say yes/no or let them go.")
        if health and health.get("steps"):
            st = list(health["steps"].values())
            if len(st) >= 6:
                last3, prev = sum(st[-3:]) / 3, sum(st[:-3]) / max(1, len(st) - 3)
                if prev and last3 < prev * 0.7:
                    out.append(f"🚶 Steps down {round(100 - 100 * last3 / prev)}% the last 3 days.")
        for h in self.countdown(today):
            if h["days_left"] <= 7:
                out.append(f"🏁 {h['name']}: {h['days_left']} day(s) to submit.")
        learning = skills.morning_line(today) if self.cfg.skills_nudges else None
        return ([learning] if learning else []) + out[:6 if learning else 7]

    async def today(self, emit: Emit) -> list[str]:
        out = []
        try:
            evs = await self.hub.calendar(1, emit)
            day = date.today().isoformat()
            evs = [e for e in evs if str(e.get("start", ""))[:10] <= day]
            out.append(f"📅 {len(evs)} event(s) today" + (": " + ", ".join(
                f"{str(e.get('start', ''))[11:16]} {e.get('summary', '')}".strip()
                for e in evs[:4]) if evs else ""))
        except ConnectorError:
            pass
        try:
            ts = await self.hub.tasks(emit)
            due = [t["title"] for t in ts if t.get("due") and t["due"][:10] == date.today().isoformat()]
            if due:
                out.append("✅ Due today: " + ", ".join(due[:5]))
        except ConnectorError:
            pass
        pending = self.approvals.pending_count()
        if pending:
            out.append(f"📋 {pending} card(s) in your Inbox")
        return out

    # ---- the drop -------------------------------------------------------------------

    async def build(self, emit: Emit, sections=SECTIONS, late: bool = False,
                    note: str = "") -> dict:
        sections = [s for s in SECTIONS if s in sections]
        if self.router.privacy:  # local-only: nothing public is fetched
            sections = [s for s in sections if s in ("insights", "today")]
        res: dict = {"date": date.today().isoformat(), "made_at": datetime.now().isoformat(timespec="seconds"),
                     "late": late, "note": note, "sections": sections}
        jobs = {"hackathons": self.hackathons(emit), "news": self.news(emit),
                "insights": self.insights(emit), "today": self.today(emit)}
        got = await asyncio.gather(*(jobs[s] for s in sections), return_exceptions=True)
        for s, g in zip(sections, got):
            if isinstance(g, Exception):
                await emit("error", f"morning {s}: {type(g).__name__}: {str(g)[:120]}", ok=False)
                g = None
            res[s] = g
        for s in set(jobs) - set(sections):
            jobs[s].close()
        res["text"] = render(res)
        drop_path().write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        return res


def render(d: dict) -> str:
    out = []
    if d.get("late"):
        out.append("(Missed 8am while the laptop was off. Here's today's.)")
    if d.get("note"):
        out.append(d["note"])
    h = d.get("hackathons")
    if h:
        lines = feeds.hackathon_lines(h["top"], len(h["top"]))
        if lines:
            k = len(h.get("cards") or [])
            head = f"🏆 Hackathons ({k} new in your Inbox)" if k else "🏆 Hackathons"
            out.append(head + "\n" + "\n".join(lines))
        if h.get("countdown"):
            out.append("🏁 " + ", ".join(f"{c['name']} {c['days_left']}d" for c in h["countdown"][:3]))
    n = d.get("news")
    if n and n.get("text"):
        out.append("📰 Tech news\n" + n["text"])
    if d.get("insights"):
        out.append("💡 Insights\n" + "\n".join(d["insights"]))
    if d.get("today"):
        out.append("\n".join(d["today"]))
    return "\n\n".join(out) or "Nothing new this morning."


def _key(name: str) -> str:
    from amrit.scout import _norm_name

    return _norm_name(name)

