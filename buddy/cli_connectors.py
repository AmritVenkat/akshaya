"""CLI views for connectors: buddy github | leetcode | google | mail | calendar | tasks | brief."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from rich.console import Console
from rich.table import Table

from buddy import client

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


def google_cmd(action: str) -> int:
    from buddy.connectors import google as gg

    if action == "login":
        try:
            who = gg.login()
        except gg.NeedsLogin as e:
            err.print(f"[red]✖ {e}[/]")
            return 1
        console.print(f"[green]✔ Google connected:[/] {who}. Token saved in Windows Credential Manager.")
        try:
            asyncio.run(client.call("google_changed"))
        except client.DaemonNotRunning:
            pass
        return 0
    if action == "logout":
        gg.logout()
        console.print("Google disconnected. Also remove access at myaccount.google.com/permissions.")
        return 0
    if not gg.client_file().exists():
        console.print(f"[yellow]![/] OAuth client file missing: {gg.client_file()}")
        return 1
    if not gg.is_connected():
        console.print("[yellow]![/] Not signed in. Run: [bold]buddy google login[/]")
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
        console.print(f"{dot}[dim]{when}[/]  [bold]{m['from'][:30]}[/]  {m['subject'][:70]}",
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


def add_parsers(sub) -> None:
    g = sub.add_parser("github", help="repos, PRs, CI, stale branches")
    g.add_argument("--force", action="store_true", help="skip the cache")
    lc = sub.add_parser("leetcode", help="streak, weak topics, next problem")
    lc.add_argument("--force", action="store_true")
    go = sub.add_parser("google", help="connect Gmail, Calendar and Tasks")
    go.add_argument("action", nargs="?", default="status", choices=["login", "logout", "status"])
    m = sub.add_parser("mail", help="important unread mail (or a Gmail search)")
    m.add_argument("query", nargs="*", help='Gmail search, e.g. "hackathon newer_than:7d"')
    m.add_argument("-n", type=int, default=15)
    m.add_argument("--force", action="store_true")
    c = sub.add_parser("calendar", help="upcoming events")
    c.add_argument("--days", type=int, default=7)
    c.add_argument("--force", action="store_true")
    t = sub.add_parser("tasks", help="open Google Tasks")
    t.add_argument("--force", action="store_true")
    b = sub.add_parser("brief", help="today's tasks, events, mail, streak, repo health")
    b.add_argument("--force", action="store_true")


def dispatch(args) -> int | None:
    if args.cmd == "github":
        return github_cmd(args.force)
    if args.cmd == "leetcode":
        return leetcode_cmd(args.force)
    if args.cmd == "google":
        return google_cmd(args.action)
    if args.cmd == "mail":
        return mail_cmd(args.query, args.n, args.force)
    if args.cmd == "calendar":
        return calendar_cmd(args.days, args.force)
    if args.cmd == "tasks":
        return tasks_cmd(args.force)
    if args.cmd == "brief":
        return brief_cmd(args.force)
    return None
