"""Your profile: tech stack, skills, certificates, education, links and resume.

Stored as ~/.akshaya/profile.json, on this laptop only. Nothing here is sent to a model.
The tech stack is also worked out from the git repos Akshaya has scanned, so it fills itself.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from pathlib import Path

from akshaya import config

MAX_STR = 2000
MAX_ITEMS = 200
URL_RE = re.compile(r"^https?://", re.I)

# field -> allowed keys of each item (lists of objects)
LISTS = {
    "skills": ("name", "level", "group"),
    "stack": ("name", "kind"),
    "certificates": ("title", "issuer", "date", "url", "vault_id"),
    "education": ("school", "degree", "years", "score", "vault_id"),
    "experience": ("role", "org", "years", "detail"),
    "links": ("label", "url"),
}
TEXT = ("name", "headline", "location", "about", "resume_vault_id", "bot_name")


def path() -> Path:
    return config.home() / "profile.json"


def empty() -> dict:
    return {**{k: "" for k in TEXT}, **{k: [] for k in LISTS}}


def _s(v, limit: int = MAX_STR) -> str:
    return str(v if v is not None else "").strip()[:limit]


def clean(raw: dict) -> dict:
    """Keep only known fields with sane types and sizes. Links must be http(s)."""
    out = empty()
    if not isinstance(raw, dict):
        return out
    for k in TEXT:
        out[k] = _s(raw.get(k), 4000 if k == "about" else 300)
    from akshaya.naming import clean as clean_name

    out["bot_name"] = clean_name(raw.get("bot_name"))
    for k, keys in LISTS.items():
        items = raw.get(k) or []
        if not isinstance(items, list):
            continue
        for it in items[:MAX_ITEMS]:
            if not isinstance(it, dict):
                continue
            row = {f: _s(it.get(f), 300) for f in keys}
            if k == "skills":
                try:
                    row["level"] = max(1, min(5, int(it.get("level") or 3)))
                except (TypeError, ValueError):
                    row["level"] = 3
            for f in ("url",):
                if f in row and row[f] and not URL_RE.match(row[f]):
                    row[f] = ""
            if any(v for f, v in row.items() if f != "level"):
                out[k].append(row)
    return out


def load() -> dict:
    try:
        return clean(json.loads(path().read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return empty()


def save(profile: dict) -> dict:
    p = clean(profile)
    f = path()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(p, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, f)
    return p


def auto_stack(projects: list[dict]) -> list[dict]:
    """Tech used across your repos, most used first: [{"name": "Python", "repos": 6}]."""
    count: Counter[str] = Counter()
    for p in projects:
        for s in set(p.get("stack") or []):
            count[s] += 1
    return [{"name": n, "repos": c} for n, c in count.most_common(40)]


def auto_projects(projects: list[dict], n: int = 12) -> list[dict]:
    rows = [p for p in projects if not p.get("skipped")]
    rows.sort(key=lambda p: p.get("last_commit_t") or 0, reverse=True)
    return [{"name": p["name"], "stack": p.get("stack") or [], "commits": p.get("commits", 0),
             "last_commit_t": p.get("last_commit_t") or 0,
             "remote": p.get("remote") if URL_RE.match(p.get("remote") or "") else ""}
            for p in rows[:n]]
