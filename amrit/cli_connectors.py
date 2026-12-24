"""CLI views for connectors: amrit github | leetcode | google | mail | calendar | tasks | brief."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from rich.console import Console
from rich.markup import escape
from rich.table import Table

from amrit.naming import bot_name
from amrit import client

console = Console(highlight=False)
err = Console(stderr=True, highlight=False)


def _call(method: str, params: dict | None = None, status: str = "Fetching…"):
    try:
        with console.status(status):
            msg = asyncio.run(client.call(method, params or {}))
    except client.DaemonNotRunning as e:
        err.print(f"[red]{e}[/]")
        return None
    if msg.get("type") == "error":
        err.print(f"[red]✖ {msg['message']}[/]")
        return None
    return msg["data"]


def _ago(t: float) -> str:
    d = time.time() - t
    if d < 3600:
        return f"{int(d // 60)}m"
    if d < 86400:
        return f"{int(d // 3600)}h"
    return f"{int(d // 86400)}d"


def github_cmd(force: bool) -> int:
    s = _call("github", {"force": force}, "Asking GitHub…")
    if s is None:
        return 1
    console.print(f"[bold]GitHub[/] · {s['login']}")
    if s["failing_ci"]:
        console.print(f"[bold red]✖ failing CI:[/] {', '.join(s['failing_ci'])}")
    t = Table(show_edge=False)
    for col in ("repo", "lang", "pushed", "issues", "CI", "stale branches"):
        t.add_column(col)
    for r in s["repos"]:
        ci = r["ci"]
        ci_txt = "-" if not ci else {"success": "[green]✔[/]", "failure": "[red]✖[/]"}.get(
            ci["conclusion"] or "", f"[yellow]{ci['status']}[/]")
        t.add_row(r["name"].split("/")[-1] + (" 🔒" if r["private"] else ""), r["language"] or "",
                  _ago(r["pushed_t"]), str(r["open_issues"]), ci_txt,
                  ", ".join(f"{b['name']} ({b['days']}d)" for b in r["stale_branches"]))
    console.print(t)
    for title, items in (("Your open PRs", s["my_open_prs"]),
                         ("Review requested", s["review_requests"]),
                         ("Assigned issues", s["assigned_issues"])):
        if items:
            console.print(f"\n[bold]{title}[/]")
            for p in items[:10]:
                flag = " [yellow](forgotten 14d+)[/]" if p.get("forgotten") else ""
                console.print(f"  {p['repo']}#{p['number']} {p['title']}{flag}")
    return 0


def leetcode_cmd(force: bool) -> int:
    d = _call("leetcode", {"force": force}, "Asking LeetCode…")
    if d is None:
        return 1
    p, pick = d
    s = p["solved"]
    fire = "🔥" if p["streak"] else ""
    console.print(f"[bold]LeetCode[/] · {p['username']}  rank {p['ranking']:,}")
    console.print(f"  solved [bold]{s.get('All', 0)}[/]  ([green]E {s.get('Easy', 0)}[/]  "
                  f"[yellow]M {s.get('Medium', 0)}[/]  [red]H {s.get('Hard', 0)}[/])")
    console.print(f"  streak {fire} [bold]{p['streak']}[/] days   active days {p['active_days']}   "
                  + ("[green]✔ submitted today[/]" if p["submitted_today"]
                     else "[yellow]nothing today yet[/]"))
    console.print("  weakest topics: " + ", ".join(f"{t['name']} ({t['solved']})"
                                                    for t in p["weak_topics"]))
    if p["recent"]:
        console.print("  recent: " + "; ".join(f"{r['title']} ({_ago(r['t'])})"
                                                for r in p["recent"][:4]))
    if pick:
        console.print(f"\n[bold]Next problem →[/] {pick['title']} "
                      f"[dim]({pick['difficulty']}, {pick['topic']}, {pick['acceptance']}%)[/]")
        console.print(f"  {pick['url']}")
    return 0


def _google_changed() -> None:
    try:
        asyncio.run(client.call("google_changed"))
    except client.DaemonNotRunning:
        pass


def google_cmd(action: str, account: str | None = None) -> int:
    from amrit.connectors import google as gg

    try:
        label = gg.extra_label(account)
    except gg.NeedsLogin as e:
        err.print(f"[red]✖ {e}[/]")
        return 1
    if action == "login":
        if label:
            console.print(f"Account '{label}' gets [bold]read-only mail access[/] (gmail.readonly): "
                          "no sending, drafts, calendar or tasks.")
            console.print(gg.TEST_USER_HINT, style="dim", markup=False)
        try:
            who = gg.login(account)
        except gg.NeedsLogin as e:
            err.print(f"[red]✖ {e}[/]")
            return 1
        except Exception as e:
            err.print(f"✖ Google sign-in failed: {type(e).__name__}: {str(e)[:160]}", markup=False)
            if "access_denied" in str(e).lower() or "accessdenied" in type(e).__name__.lower():
                err.print(gg.TEST_USER_HINT, markup=False)
            return 1
        console.print(f"[green]✔ Google connected:[/] {who}" + (f" as '{label}'" if label else "")
                      + ". Token saved in Windows Credential Manager.")
        _google_changed()
        return 0
    if action == "logout":
        gg.logout(label)
        _google_changed()
        what = f"Google account '{label}'" if label else "Google"
        console.print(f"{what} disconnected. Also remove access at myaccount.google.com/permissions.")
        return 0
    if action == "accounts":
        gg.remember_main_email()
        found = gg.accounts()
        if not found:
            console.print("[yellow]![/] Not signed in. Run: [bold]amrit google login[/]")
            return 1
        for a in found:
            scope = "Gmail, Calendar, Tasks" if a["label"] == gg.MAIN else "mail only, read-only"
            console.print(f"  {a['label']:<20}  {a['email'] or '(address unknown)'}  ({scope})",
                          markup=False)
        return 0
    if label:
        try:
            with console.status("Checking Google…"):
                who = gg.account(label)
        except gg.NeedsLogin as e:
            err.print(f"[red]✖ {e}[/]")
            return 1
        console.print(f"[green]✔ Google account '{label}' connected:[/] {who}")
        return 0
    if not gg.client_file().exists():
        console.print(f"[yellow]![/] OAuth client file missing: {gg.client_file()}")
        return 1
    if not gg.is_connected():
        console.print("[yellow]![/] Not signed in. Run: [bold]amrit google login[/]")
        return 1
    try:
        with console.status("Checking Google…"):
            who = gg.account()
    except gg.NeedsLogin as e:
        err.print(f"[red]✖ {e}[/]")
        return 1
    console.print(f"[green]✔ Google connected:[/] {who}")
    return 0


def mail_cmd(query: list[str], n: int, force: bool) -> int:
    q = " ".join(query) or None
    mails = _call("mail", {"query": q, "n": n, "force": force}, "Reading Gmail…")
    if mails is None:
        return 1
    if not mails:
        console.print("[dim]No matching mail.[/]")
    for m in mails:
        when = datetime.fromtimestamp(m["t"]).strftime("%d %b %H:%M")
        dot = "[bold cyan]●[/] " if m["unread"] else "  "
        box = m.get("account", "main")
        tag = f"[magenta]{box}[/] " if box != "main" else ""
        console.print(f"{dot}[dim]{when}[/]  {tag}[bold]{m['from'][:30]}[/]  {m['subject'][:70]}",
                      markup=True)
        console.print(f"     {m['snippet'][:110]}", style="dim", markup=False)
    return 0


def calendar_cmd(days: int, force: bool) -> int:
    evs = _call("calendar", {"days": days, "force": force}, "Reading Calendar…")
    if evs is None:
        return 1
    if not evs:
        console.print(f"[dim]Nothing in the next {days} days.[/]")
    for e in evs:
        start = e["start"][:10] if e["all_day"] else e["start"][:16].replace("T", " ")
        console.print(f"  [cyan]{start}[/]  {e['summary']}"
                      + (f" [dim]@ {e['location']}[/]" if e["location"] else ""))
    return 0


def health_cmd(action: str, days: int, force: bool) -> int:
    from amrit.connectors import health as hl

    if action == "login":
        try:
            hl.login()
        except hl.NeedsLogin as e:
            err.print(f"[red]✖ {e}[/]")
            return 1
        console.print("[green]✔ Google Health connected.[/] Token saved in Windows Credential Manager.")
        console.print("[dim]If it says ACCOUNT_NOT_LINKED later: sign in once to the Google Health app on your phone.[/]")
        return 0
    if action == "logout":
        hl.logout()
        console.print("Google Health disconnected. Also remove access at myaccount.google.com/permissions.")
        return 0
    if not hl.is_connected():
        console.print("[yellow]![/] Fitness isn't connected. Run: [bold]amrit health login[/]")
        return 1
    s = _call("health", {"days": days, "force": force}, "Reading Google Health…")
    if s is None:
        return 1
    console.print(hl.summary_text(s))
    for e in s.get("errors", []):
        console.print(f"[dim]  ({e})[/]")
    return 0


def tasks_cmd(force: bool) -> int:
    ts = _call("tasks", {"force": force}, "Reading Google Tasks…")
    if ts is None:
        return 1
    if not ts:
        console.print("[dim]No open tasks.[/]")
    for t in ts:
        due = f" [yellow](due {t['due'][:10]})[/]" if t["due"] else ""
        console.print(f"  ☐ {t['title']}{due}")
    return 0


def morning_cmd(force: bool, push: bool) -> int:
    d = _call("morning", {"force": force or push, "push": push},
              "Building your morning drop (hackathons, news, insights)…")
    if d is None:
        return 1
    from rich.text import Text

    console.print(f"[bold cyan]☀️ Morning drop[/] · {d.get('date', '')} {str(d.get('made_at', ''))[11:16]}\n")
    console.print(Text(d.get("text") or ""))   # plain text: feed titles are never markup
    if push:
        console.print("\n[dim]Sent to your phone.[/]")
    return 0


def brief_cmd(force: bool) -> int:
    b = _call("brief", {"force": force}, "Putting your brief together…")
    if b is None:
        return 1
    hour = datetime.now().hour
    hello = "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"
    console.print(f"[bold cyan]{hello}![/] Here's your day · {datetime.now():%A %d %B}\n")

    def section(title: str, key: str, render) -> None:
        console.print(f"[bold]{title}[/]")
        if b[key]["ok"]:
            render(b[key]["data"])
        else:
            console.print(f"  [dim]unavailable: {b[key]['error']}[/]")
        console.print()

    def cal(evs):
        if not evs:
            console.print("  [dim]nothing scheduled[/]")
        for e in evs:
            start = "all day" if e["all_day"] else e["start"][11:16]
            console.print(f"  [cyan]{start}[/]  {e['summary']}")

    def tasks(ts):
        if not ts:
            console.print("  [dim]no open tasks[/]")
        for t in ts[:8]:
            console.print(f"  ☐ {t['title']}" + (f" [yellow](due {t['due'][:10]})[/]"
                                                  if t["due"] else ""))

    def mail(ms):
        if not ms:
            console.print("  [dim]inbox zero for important mail[/]")
        for m in ms[:6]:
            console.print(f"  ● {m['from'][:28]} · {m['subject'][:60]}")

    def leet(d):
        p, pick = d
        status = "[green]✔ done today[/]" if p["submitted_today"] else "[yellow]not yet today[/]"
        console.print(f"  🔥 streak {p['streak']} · {status} · {p['solved'].get('All', 0)} solved")
        if pick:
            console.print(f"  next: {pick['title']} ({pick['difficulty']}, {pick['topic']}) "
                          f"[dim]{pick['url']}[/]")

    def git(s):
        if s["failing_ci"]:
            console.print(f"  [red]✖ failing CI:[/] {', '.join(s['failing_ci'])}")
        forgotten = [p for p in s["my_open_prs"] if p.get("forgotten")]
        console.print(f"  {len(s['my_open_prs'])} open PRs"
                      + (f" ({len(forgotten)} forgotten)" if forgotten else "")
                      + f" · {len(s['review_requests'])} review requests"
                      + f" · {len(s['assigned_issues'])} assigned issues")

    section("📅 Today", "calendar", cal)
    section("✅ Tasks", "tasks", tasks)
    section("✉️  Important mail", "mail", mail)
    section("🧩 LeetCode", "leetcode", leet)
    section("🐙 GitHub", "github", git)
    return 0


# ---- inbox / scout ------------------------------------------------------

def _rpc(method: str, params: dict):
    try:
        msg = asyncio.run(client.call(method, params))
    except client.DaemonNotRunning as e:
        err.print(f"[red]{e}[/]")
        return None
    if msg.get("type") == "error":
        err.print(f"[red]✖ {msg['message']}[/]")
        return None
    return msg


def _show_card(c: dict) -> None:
    p = c["payload"]
    kind_icon = {"hackathon": "🏆", "task": "✅", "event": "📅", "draft": "✉️", "save_recipe": "🔁", "claude_hooks": "🔌"}.get(c["kind"], "📋")
    score = f"  [dim]fit {c['score']:.0f}/10[/]" if c["kind"] == "hackathon" else ""
    console.print(f"\n{kind_icon} [bold]#{c['id']} {escape(str(c['title']))}[/]{score}")
    for label, key in (("deadline", "deadline"), ("due", "due"), ("theme", "theme"),
                       ("mode", "mode"), ("where", "location"), ("prize", "prize"),
                       ("why you", "why"), ("link", "url"), ("from", "source")):
        if p.get(key):
            console.print(f"   [dim]{label:>8}[/]  {escape(str(p[key]))}")
    console.print("   [dim]on Yes:[/]")
    for s in c.get("plan", []):
        console.print(f"     • {escape(str(s))}")


def _decide(cid: int, yes: bool, dry: bool = False) -> int:
    with console.status("Working on it…" if yes else "Noting that…"):
        res = _rpc("decide", {"id": cid, "yes": yes, "dry_run": dry})
    if res is None:
        return 1
    if res.get("dry_run"):
        console.print(f"[bold]Dry run[/] for #{cid}, nothing changed. On Yes {bot_name()} would:")
        for s in res["plan"]:
            console.print(f"  • {s}")
        return 0
    if not yes:
        console.print(f"[dim]✖ #{cid} declined. It won't come back.[/]")
        return 0
    color = {"done": "green", "partial": "yellow", "failed": "red"}[res["status"]]
    console.print(f"[{color}]● #{cid} {res['status']}[/]")
    for part in res["result"].split("; "):
        bad = part.startswith("FAILED")
        console.print(f"  {'[red]✖[/]' if bad else '[green]✔[/]'} {part.replace('FAILED ', '')}")
    return 0 if res["status"] != "failed" else 1


def inbox_cmd(action: str | None, cid: int | None, dry: bool, show_all: bool) -> int:
    if action in ("yes", "no"):
        if cid is None:
            err.print("[red]Usage:[/] amrit inbox yes <id>")
            return 1
        return _decide(cid, action == "yes", dry)
    res = _rpc("inbox", {"status": "all" if show_all else "pending", "limit": 30})
    if res is None:
        return 1
    cards = res["cards"]
    if show_all:
        for c in cards:
            console.print(f"  #{c['id']:<4} {c['status']:<9} {c['kind']:<9} {c['title'][:60]}"
                          + (f"  [dim]{c['result'][:60]}[/]" if c["result"] else ""))
        return 0
    if not cards:
        console.print("[green]📭 Inbox empty.[/] Nothing waiting for you.")
        return 0
    console.print(f"[bold]📬 {len(cards)} waiting for your yes/no[/]  "
                  "[dim](y = yes, n = no, s = skip, d = dry run, q = quit)[/]")
    for c in cards:
        _show_card(c)
        while True:
            try:
                ans = console.input("   [bold]yes / no / skip?[/] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                console.print()
                return 0
            if ans in ("q", "quit"):
                return 0
            if ans in ("s", "skip", ""):
                break
            if ans in ("d", "dry"):
                _decide(c["id"], True, dry=True)
                continue
            if ans in ("y", "yes", "n", "no"):
                _decide(c["id"], ans.startswith("y"))
                break
    return 0


def scout_cmd(dry: bool) -> int:
    from amrit.render import event_line

    async def run():
        async for m in client.stream("scout", {"dry_run": dry}):
            if m["type"] == "event":
                line = event_line(m["event"], show_trigger=False)
                line.stylize("dim")
                console.print(line)
            elif m["type"] == "error":
                err.print(f"[red]✖ {m['message']}[/]")
                return 1
            elif m["type"] == "done":
                r = m["result"]
                for n in r["notes"]:
                    console.print(f"[yellow]! {n}[/]")
                console.print(f"\n[bold]Found {r['found']}, {r['new']} new.[/]")
                for c in r["picked"]:
                    console.print(f"  [bold]{c['score']:.0f}/10[/] {c['name']}"
                                  + (f" [dim](deadline {c['deadline']})[/]" if c["deadline"] else "")
                                  + (f"\n        [dim]{c['why']}[/]" if c["why"] else ""))
                if dry:
                    console.print("[dim]Dry run: no cards made.[/]")
                elif r["cards"]:
                    console.print(f"\n[green]📬 {len(r['cards'])} new cards.[/] Review: [bold]amrit inbox[/]")
                else:
                    console.print("[dim]No new cards this time.[/]")
                return 0
        return 1

    try:
        return asyncio.run(run())
    except client.DaemonNotRunning as e:
        err.print(f"[red]{e}[/]")
        return 1


def add_parsers(sub) -> None:
    ib = sub.add_parser("inbox", help="Yes/No cards waiting for you")
    ib.add_argument("action", nargs="?", choices=["yes", "no"])
    ib.add_argument("id", nargs="?", type=int)
    ib.add_argument("--dry-run", action="store_true", help="show what Yes would do")
    ib.add_argument("--all", action="store_true", help="history of every card")
    sc = sub.add_parser("scout", help="look for hackathons now")
    sc.add_argument("--dry-run", action="store_true", help="rank but make no cards")
    g = sub.add_parser("github", help="repos, PRs, CI, stale branches")
    g.add_argument("--force", action="store_true", help="skip the cache")
    lc = sub.add_parser("leetcode", help="streak, weak topics, next problem")
    lc.add_argument("--force", action="store_true")
    go = sub.add_parser("google", help="connect Gmail, Calendar and Tasks")
    go.add_argument("action", nargs="?", default="status",
                    choices=["login", "logout", "status", "accounts"])
    go.add_argument("--account", help="an extra, mail-only Gmail account, e.g. hack")
    m = sub.add_parser("mail", help="important unread mail (or a Gmail search)")
    m.add_argument("query", nargs="*", help='Gmail search, e.g. "hackathon newer_than:7d"')
    m.add_argument("-n", type=int, default=15)
    m.add_argument("--force", action="store_true")
    c = sub.add_parser("calendar", help="upcoming events")
    c.add_argument("--days", type=int, default=7)
    c.add_argument("--force", action="store_true")
    t = sub.add_parser("tasks", help="open Google Tasks")
    t.add_argument("--force", action="store_true")
    h = sub.add_parser("health", help="steps, sleep and resting heart rate (Google Health)")
    h.add_argument("action", nargs="?", default="show", choices=["show", "login", "logout"])
    h.add_argument("--days", type=int, default=7)
    h.add_argument("--force", action="store_true")
    mo = sub.add_parser("morning", help="the morning drop: new hackathons, tech news, insights")
    mo.add_argument("--force", action="store_true", help="build a new one now")
    mo.add_argument("--push", action="store_true", help="build it and send it to your phone")
    b = sub.add_parser("brief", help="today's tasks, events, mail, streak, repo health")
    b.add_argument("--force", action="store_true")


def dispatch(args) -> int | None:
    if args.cmd == "inbox":
        return inbox_cmd(args.action, args.id, args.dry_run, args.all)
    if args.cmd == "scout":
        return scout_cmd(args.dry_run)
    if args.cmd == "github":
        return github_cmd(args.force)
    if args.cmd == "leetcode":
        return leetcode_cmd(args.force)
    if args.cmd == "google":
        return google_cmd(args.action, args.account)
    if args.cmd == "mail":
        return mail_cmd(args.query, args.n, args.force)
    if args.cmd == "calendar":
        return calendar_cmd(args.days, args.force)
    if args.cmd == "tasks":
        return tasks_cmd(args.force)
    if args.cmd == "brief":
        return brief_cmd(args.force)
    if args.cmd == "morning":
        return morning_cmd(args.force, args.push)
    if args.cmd == "health":
        return health_cmd(args.action, args.days, args.force)
    return None
