"""The tool router: for each chat message, pick the local model, a cloud model, or a web
search first (then a cloud model answers with the results).

It is plain rules, no extra model call, so it adds no delay and no tokens:
  1. Local-only mode on            -> local model, no web.
  2. Your files/repo/mail are in the prompt (and cloud snippets are off) -> local model.
  3. Starts with "local:" / "offline:"   -> local model.
     Starts with "web:" / "search:"      -> web search.
  4. Needs fresh facts (news, latest, prices, weather, scores, "search the web", "check
     online", a site like Devpost or Unstop, hackathons, a recent year) and a Tavily or
     Brave key exists -> web search, then a cloud model. Hackathon questions search each
     platform separately (Devpost, Unstop, Devfolio, MLH) for the months asked about.
  5. Short and simple                     -> the fast cloud model ("quick").
  6. Everything else                      -> the strong cloud model ("chat").
Every choice is shown as an event with the reason, so you can see why.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

PREFIX = re.compile(r"^\s*(?P<p>local|offline|web|search)\s*:\s*", re.I)
WEB_INTENT = re.compile(
    r"\b(latest|news|headlines?|current(ly)?|right now|this week'?s|today'?s|recent(ly)?|"
    r"price of|prices?|stock|weather|forecast for|score|who won|results? of|release date|"
    r"released|launch(ed)?|search (the )?(web|internet|online)|google (it|this|that)|"
    r"look (it |this |that )?up online|on the web|trending|exchange rate)\b", re.I)
SITES = re.compile(r"\b(devpost|unstop|devfolio|mlh|major league hacking|hackerearth|kaggle|"
                   r"hack2skill|dorahacks|lablab|internshala|linkedin|reddit|youtube|amazon|"
                   r"flipkart|wikipedia|stack ?overflow)\b", re.I)
ONLINE = re.compile(r"\b(check|search|browse|find|look|go) (through |on |up |for )?(the |all )?"
                    r"(web|webs|websites?|sites?|internet|online)\b|\bonline\b|\bwebsites?\b|"
                    r"\b(upcoming|open now|deadlines? (in|around|before))\b", re.I)
HACK = re.compile(r"\b(hackathons?|hackthons?|buildathons?|ideathons?|coding contests?|"
                  r"competitions?|devpost|unstop|devfolio|mlh|hackerearth|dorahacks|hack2skill|"
                  r"submissions? (deadline|date|around|by|in|before))\b", re.I)
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
MONTH_RE = re.compile(r"\b(jan(uary)?|feb(ruary)?|mar(ch)?|apr(il)?|may|june?|july?|aug(ust)?|"
                      r"sep(t(ember)?)?|oct(ober)?|nov(ember)?|dec(ember)?)\b", re.I)
PLATFORMS = {"devpost": "devpost.com", "unstop": "unstop.com", "devfolio": "devfolio.co",
             "mlh": "mlh.io", "hackerearth": "hackerearth.com", "dorahacks": "dorahacks.io",
             "hack2skill": "hack2skill.com", "kaggle": "kaggle.com", "lablab": "lablab.ai"}
HEAVY = re.compile(r"\b(write|code|debug|fix|explain|step by step|compare|design|plan|essay|"
                   r"algorithm|prove|analy[sz]e|refactor|review|summari[sz]e)\b|```", re.I)


# about Amrit's own things: nothing on the web can answer these
OWN = re.compile(
    r"\bmy (\w+ )?(inbox|cards?|recipes?|jobs|timer|vault|settings)\b|\binbox\b|"
    r"\b(hackathon|approval|pending) cards?\b|\bcards? #?\d+|\bcard (as )?(yes|no)\b|"
    r"\b(focus|local[- ]only) mode\b|\bsaved recipes?\b|\brecipes? (named|called)\b|"
    r"\b(recurring|scheduled) jobs?\b|\b(start|stop|set) (a |the )?timer\b", re.I)


@dataclass
class Choice:
    tool: str            # "local" | "api" | "web"
    task: str            # router task: private | quick | chat
    reason: str
    query: str           # the message with any "web:" style prefix removed
    queries: tuple = ()  # the web searches to run (web only)


def web_queries(q: str, today: date | None = None) -> list[str]:
    """Search words for the web. A hackathon question becomes one search per platform for
    the months asked about; anything else is searched as written (trimmed)."""
    today = today or date.today()
    if not HACK.search(q):
        return [re.sub(r"\s+", " ", q).strip()[:350]]
    months, years = [], set()
    for m in MONTH_RE.finditer(q):
        i = MONTHS.index(m.group(1)[:3].lower())
        y = today.year + (1 if i + 1 < today.month else 0)
        if MONTHS[i] not in months:
            months.append(MONTHS[i])
            years.add(y)
    when = " ".join(m.capitalize() for m in months) + (" " + " ".join(map(str, sorted(years))) if years else "")
    when = when.strip() or str(today.year)
    named = [d for k, d in PLATFORMS.items() if k in q.lower()]
    sites = named or ["devpost.com", "unstop.com", "devfolio.co", "mlh.io"]
    qs = [f"site:{s} hackathon {when} submission deadline" for s in sites[:5]]
    qs.append(f"online hackathon {when} registration open deadline students")
    return qs


def choose(text: str, *, privacy: bool, private_ctx: bool, can_search: bool,
           web_on: bool = True, no_web: bool = False) -> Choice:
    m = PREFIX.match(text)
    forced = m.group("p").lower() if m else ""
    q = text[m.end():] if m else text
    if privacy:
        return Choice("local", "private", "local-only mode is on", q)
    if forced in ("local", "offline"):
        return Choice("local", "private", "you asked for the local model", q)
    year = re.search(r"\b(20\d\d)\b", q)
    fresh = (forced in ("web", "search") or bool(WEB_INTENT.search(q)) or bool(SITES.search(q))
             or bool(ONLINE.search(q)) or bool(HACK.search(q))
             or bool(year and int(year.group(1)) >= date.today().year - 1))
    if forced not in ("web", "search") and (no_web or OWN.search(q)):
        # mail or files are in this answer, or it is about Amrit itself: no web search
        fresh = False
    if private_ctx:
        # only your own words go to the search engine; the answer is written locally
        if fresh and can_search and web_on:
            return Choice("web", "private", "searching the web; the answer stays on this laptop "
                          "because this chat has your private data", q, tuple(web_queries(q)))
        return Choice("local", "private", "your files or accounts are in this answer, so it "
                      "stays on this laptop", q)
    if fresh:
        if not web_on:
            return Choice("api", "chat", "web search is off in [tools]", q)
        if not can_search:
            return Choice("api", "chat", "this needs the web, but there is no Tavily or Brave "
                          "key (amrit keys add tavily ...)", q)
        qs = tuple(web_queries(q))
        why = ("hackathon search across " + str(len(qs)) + " sources") if HACK.search(q) else \
            "needs fresh information from the web"
        return Choice("web", "chat", why, q, qs)
    if len(q) <= 80 and not HEAVY.search(q):
        return Choice("api", "quick", "short question: fast cloud model", q)
    return Choice("api", "chat", "needs a strong model", q)
