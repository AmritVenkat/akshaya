"""The tool router: for each chat message, pick the local model, a cloud model, or a web
search first (then a cloud model answers with the results).

It is plain rules, no extra model call, so it adds no delay and no tokens:
  1. Local-only mode on            -> local model, no web.
  2. Your files/repo/mail are in the prompt (and cloud snippets are off) -> local model.
  3. Starts with "local:" / "offline:"   -> local model.
     Starts with "web:" / "search:"      -> web search.
  4. Needs fresh facts (news, latest, prices, weather, scores, "search the web", a recent
     year) and a Tavily or Brave key exists -> web search, then a cloud model.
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
HEAVY = re.compile(r"\b(write|code|debug|fix|explain|step by step|compare|design|plan|essay|"
                   r"algorithm|prove|analy[sz]e|refactor|review|summari[sz]e)\b|```", re.I)


@dataclass
class Choice:
    tool: str            # "local" | "api" | "web"
    task: str            # router task: private | quick | chat
    reason: str
    query: str           # the message with any "web:" style prefix removed


def choose(text: str, *, privacy: bool, private_ctx: bool, can_search: bool,
           web_on: bool = True) -> Choice:
    m = PREFIX.match(text)
    forced = m.group("p").lower() if m else ""
    q = text[m.end():] if m else text
    if privacy:
        return Choice("local", "private", "local-only mode is on", q)
    if private_ctx:
        return Choice("local", "private", "your files or accounts are in this answer, so it "
                      "stays on this laptop", q)
    if forced in ("local", "offline"):
        return Choice("local", "private", "you asked for the local model", q)
    year = re.search(r"\b(20\d\d)\b", q)
    fresh = forced in ("web", "search") or bool(WEB_INTENT.search(q)) or bool(
        year and int(year.group(1)) >= date.today().year - 1)
    if fresh:
        if not web_on:
            return Choice("api", "chat", "web search is off in [tools]", q)
        if not can_search:
            return Choice("api", "chat", "this needs the web, but there is no Tavily or Brave "
                          "key (akshaya keys add tavily ...)", q)
        return Choice("web", "chat", "needs fresh information from the web", q)
    if len(q) <= 80 and not HEAVY.search(q):
        return Choice("api", "quick", "short question: fast cloud model", q)
    return Choice("api", "chat", "needs a strong model", q)
