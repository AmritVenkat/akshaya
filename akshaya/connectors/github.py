"""GitHub: your repos, open PRs, review requests, assigned issues, CI status, stale branches.

Uses the token stored with `akshaya keys add github` (read-only scopes are enough).
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

import httpx

API = "https://api.github.com"
STALE_DAYS = 30
FORGOTTEN_PR_DAYS = 14


class GitHubError(RuntimeError):
    pass


def _ts(s: str | None) -> float:
    if not s:
        return 0.0
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


class GitHub:
    def __init__(self, token: str, timeout: float = 20):
        self._c = httpx.Client(base_url=API, timeout=timeout, headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })

    def close(self) -> None:
        self._c.close()

    def _get(self, path: str, **params):
        r = self._c.get(path, params=params)
        if r.status_code == 401:
            raise GitHubError("GitHub token rejected (401). Re-add it: akshaya keys add github")
        if r.status_code == 403 and r.headers.get("x-ratelimit-remaining") == "0":
            raise GitHubError("GitHub rate limit reached; try again later")
        if r.status_code >= 400:
            raise GitHubError(f"GitHub {path}: HTTP {r.status_code}")
        return r.json()

    def _search(self, q: str, n: int = 20) -> list[dict]:
        items = self._get("/search/issues", q=q, per_page=n, sort="updated").get("items", [])
        return [{
            "title": i["title"],
            "repo": i["repository_url"].split("/repos/", 1)[-1],
            "number": i["number"],
            "url": i["html_url"],
            "updated_t": _ts(i.get("updated_at")),
        } for i in items]

    def summary(self, repos_n: int = 15, deep_n: int = 6) -> dict:
        me = self._get("/user")["login"]
        repos = self._get("/user/repos", sort="pushed", per_page=repos_n, affiliation="owner")
        now = time.time()
        out_repos = []
        for i, r in enumerate(repos):
            item = {
                "name": r["full_name"], "private": r["private"], "url": r["html_url"],
                "pushed_t": _ts(r.get("pushed_at")), "open_issues": r.get("open_issues_count", 0),
                "default_branch": r.get("default_branch", "main"), "language": r.get("language"),
                "ci": None, "stale_branches": [],
            }
            if i < deep_n and now - item["pushed_t"] < 90 * 86400:
                runs = self._get(f"/repos/{r['full_name']}/actions/runs", per_page=1,
                                 branch=item["default_branch"]).get("workflow_runs", [])
                if runs:
                    item["ci"] = {"name": runs[0]["name"], "status": runs[0]["status"],
                                  "conclusion": runs[0]["conclusion"], "url": runs[0]["html_url"]}
                branches = self._get(f"/repos/{r['full_name']}/branches", per_page=30)
                for b in [b for b in branches if b["name"] != item["default_branch"]][:5]:
                    c = self._get(f"/repos/{r['full_name']}/commits/{b['commit']['sha']}")
                    t = _ts(c["commit"]["committer"]["date"])
                    if now - t > STALE_DAYS * 86400:
                        item["stale_branches"].append({"name": b["name"],
                                                       "days": int((now - t) // 86400)})
            out_repos.append(item)

        my_prs = self._search(f"is:pr is:open author:{me} archived:false")
        for p in my_prs:
            p["forgotten"] = now - p["updated_t"] > FORGOTTEN_PR_DAYS * 86400
        return {
            "login": me,
            "repos": out_repos,
            "my_open_prs": my_prs,
            "review_requests": self._search(f"is:pr is:open review-requested:{me} archived:false"),
            "assigned_issues": self._search(f"is:issue is:open assignee:{me} archived:false"),
            "failing_ci": [r["name"] for r in out_repos
                           if r["ci"] and r["ci"]["conclusion"] == "failure"],
        }


def summary_text(s: dict) -> str:
    """Compact text for prompts and the brief."""
    lines = [f"GitHub user {s['login']}."]
    if s["failing_ci"]:
        lines.append("Failing CI: " + ", ".join(s["failing_ci"]))
    for p in s["my_open_prs"][:8]:
        flag = " (no activity 14+ days)" if p.get("forgotten") else ""
        lines.append(f"Open PR: {p['repo']}#{p['number']} {p['title']}{flag}")
    for p in s["review_requests"][:5]:
        lines.append(f"Review requested: {p['repo']}#{p['number']} {p['title']}")
    for i in s["assigned_issues"][:5]:
        lines.append(f"Assigned issue: {i['repo']}#{i['number']} {i['title']}")
    for r in s["repos"][:10]:
        ci = f", CI {r['ci']['conclusion'] or r['ci']['status']}" if r["ci"] else ""
        stale = (f", stale branches: {', '.join(b['name'] for b in r['stale_branches'])}"
                 if r["stale_branches"] else "")
        days = int((time.time() - r["pushed_t"]) // 86400)
        lines.append(f"Repo {r['name']} ({r['language'] or '?'}), pushed {days}d ago, "
                     f"{r['open_issues']} open issues{ci}{stale}")
    return "\n".join(lines)
