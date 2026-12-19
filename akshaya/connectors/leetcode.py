"""LeetCode: streak, solved counts, recent submissions, weak topics, a suggested next problem.

Uses LeetCode's public GraphQL endpoint with only your username: no login, no key.
"""

from __future__ import annotations

import hashlib
import json
import time
from datetime import date, datetime, timezone

import httpx

URL = "https://leetcode.com/graphql/"

PROFILE_Q = """query q($u: String!) {
  matchedUser(username: $u) {
    username
    profile { ranking }
    submitStats { acSubmissionNum { difficulty count } }
    tagProblemCounts {
      advanced { tagName tagSlug problemsSolved }
      intermediate { tagName tagSlug problemsSolved }
      fundamental { tagName tagSlug problemsSolved }
    }
    userCalendar { streak totalActiveDays submissionCalendar }
  }
  recentAcSubmissionList(username: $u, limit: 15) { title titleSlug timestamp }
}"""

LIST_Q = """query l($f: QuestionListFilterInput, $skip: Int) {
  questionList(categorySlug: "", limit: 50, skip: $skip, filters: $f) {
    totalNum
    data { title titleSlug difficulty acRate isPaidOnly }
  }
}"""

# Topics that matter most for interviews and contests; weak topics are chosen from these.
CORE_TOPICS = [
    "dynamic-programming", "graph", "tree", "binary-search", "two-pointers", "sliding-window",
    "backtracking", "greedy", "heap-priority-queue", "trie", "union-find", "bit-manipulation",
    "linked-list", "stack", "hash-table", "depth-first-search", "breadth-first-search",
    "binary-tree", "prefix-sum", "monotonic-stack", "topological-sort", "shortest-path",
]


class LeetCodeError(RuntimeError):
    pass


def _post(query: str, variables: dict) -> dict:
    try:
        r = httpx.post(URL, json={"query": query, "variables": variables},
                       headers={"Content-Type": "application/json"}, timeout=20)
    except httpx.HTTPError as e:
        raise LeetCodeError(f"LeetCode unreachable: {type(e).__name__}") from e
    if r.status_code != 200:
        raise LeetCodeError(f"LeetCode HTTP {r.status_code}")
    d = r.json()
    if d.get("errors"):
        raise LeetCodeError(f"LeetCode: {d['errors'][0].get('message', 'error')}")
    return d["data"]


def profile(username: str) -> dict:
    if not username:
        raise LeetCodeError("Set your username: [leetcode] username in ~/.akshaya/config.toml")
    d = _post(PROFILE_Q, {"u": username})
    u = d.get("matchedUser")
    if not u:
        raise LeetCodeError(f"No LeetCode user {username!r}")
    solved = {s["difficulty"]: s["count"] for s in u["submitStats"]["acSubmissionNum"]}
    cal = u["userCalendar"]
    days = {int(k): v for k, v in json.loads(cal.get("submissionCalendar") or "{}").items()}
    today_utc = int(datetime.combine(datetime.now(timezone.utc).date(), datetime.min.time(),
                                     tzinfo=timezone.utc).timestamp())
    tags: dict[str, dict] = {}
    for level in ("fundamental", "intermediate", "advanced"):
        for t in u["tagProblemCounts"][level]:
            tags[t["tagSlug"]] = {"name": t["tagName"], "slug": t["tagSlug"],
                                  "solved": t["problemsSolved"]}
    core = [tags.get(s, {"name": s.replace("-", " ").title(), "slug": s, "solved": 0})
            for s in CORE_TOPICS]
    weak = sorted(core, key=lambda t: t["solved"])[:3]
    recent = [{"title": s["title"], "slug": s["titleSlug"], "t": float(s["timestamp"])}
              for s in d.get("recentAcSubmissionList") or []]
    return {
        "username": u["username"],
        "ranking": (u.get("profile") or {}).get("ranking"),
        "solved": solved,
        "streak": cal.get("streak", 0),
        "active_days": cal.get("totalActiveDays", 0),
        "submitted_today": days.get(today_utc, 0),
        "recent": recent,
        "weak_topics": weak,
    }


def suggest(p: dict, difficulty: str = "MEDIUM") -> dict | None:
    """One free problem from your weakest topic that you haven't solved recently.
    Stable for the day, so asking twice gives the same pick."""
    recent = {r["slug"] for r in p["recent"]}
    for topic in p["weak_topics"]:
        data = _post(LIST_Q, {"f": {"tags": [topic["slug"]], "difficulty": difficulty},
                              "skip": 0})["questionList"]
        pool = [q for q in data["data"] if not q["isPaidOnly"] and q["titleSlug"] not in recent]
        if not pool:
            continue
        pool.sort(key=lambda q: -q["acRate"])  # friendlier problems first
        seed = int(hashlib.sha256(f"{date.today()}{topic['slug']}".encode()).hexdigest(), 16)
        q = pool[seed % min(len(pool), 15)]
        return {"title": q["title"], "slug": q["titleSlug"], "difficulty": q["difficulty"],
                "acceptance": round(q["acRate"], 1), "topic": topic["name"],
                "url": f"https://leetcode.com/problems/{q['titleSlug']}/"}
    return None


def summary_text(p: dict, pick: dict | None = None) -> str:
    s = p["solved"]
    lines = [
        f"LeetCode {p['username']}: {s.get('All', 0)} solved (E{s.get('Easy', 0)} "
        f"M{s.get('Medium', 0)} H{s.get('Hard', 0)}), rank {p['ranking']}.",
        f"Streak {p['streak']} days; {'solved something today' if p['submitted_today'] else 'nothing submitted today yet'}.",
        "Weakest core topics: " + ", ".join(f"{t['name']} ({t['solved']})" for t in p["weak_topics"]),
    ]
    if p["recent"]:
        last = p["recent"][0]
        ago = int((time.time() - last["t"]) // 3600)
        lines.append(f"Last accepted: {last['title']} ({ago}h ago).")
    if pick:
        lines.append(f"Suggested next: {pick['title']} [{pick['difficulty']}, {pick['topic']}, "
                     f"{pick['acceptance']}% acceptance] {pick['url']}")
    return "\n".join(lines)
