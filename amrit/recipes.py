"""Saved recipes: a request you can run again by name, through the same chat path.

Stored in ~/.amrit/recipes.json. No model is called here: titles come from the prompt's
own words. A recipe holds only the request you typed (redacted), never a reply. Running it
goes through the normal chat, so writes still need a Yes on a card.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

from amrit import config
from amrit.redact import redact, redact_obj

MAX_RECIPES = 50
MAX_PROMPT = 1000
MAX_SLUG = 40
MAX_DECLINED = 500
OFFER_EVERY_S = 600
KIND = "save_recipe"   # the approval card kind

STOPWORDS = frozenset(
    "a an and any are as at be can could do does for from give how i if in is it me my of on "
    "or please show tell that the their them then there these this to up us was what when "
    "where which who will with would you your hey also just".split())

_LOCK = threading.RLock()   # cards execute in a worker thread


def path() -> Path:
    return config.home() / "recipes.json"


def _load() -> dict:
    empty = {"recipes": [], "declined": [], "last_offer": 0.0}
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except FileNotFoundError:
        return empty
    except ValueError:   # damaged: keep it aside instead of writing over it
        os.replace(path(), path().with_suffix(".bad"))
        return empty
    return {**empty, **data}


def _write(data: dict) -> None:
    from amrit.daemon import _owner_only

    path().parent.mkdir(parents=True, exist_ok=True)
    tmp = path().with_suffix(".tmp")
    tmp.write_text("", encoding="utf-8")
    _owner_only(tmp)   # before the content goes in; the rename keeps it
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path())


def _norm(prompt: str) -> str:
    return " ".join(redact(prompt).split()).lower()


def prompt_hash(prompt: str) -> str:
    return hashlib.sha256(_norm(prompt).encode("utf-8", "replace")).hexdigest()[:24]


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return s[:MAX_SLUG].strip("-") or "recipe"


def _unique(slug: str, taken: set[str]) -> str:
    name, n = slug, 2
    while name in taken:
        name = f"{slug[:MAX_SLUG - len(str(n)) - 1]}-{n}"
        n += 1
    return name


def suggest(prompt: str, tools: list[str]) -> dict:
    """A proposed recipe for this prompt: title and free name, from its first words."""
    clean = redact(prompt).strip()
    words = re.findall(r"[^\W_]+(?:'[^\W_]+)?", re.sub(r"\[REDACTED[^\]]*\]", " ", clean))
    picked = [w for w in words if w.lower() not in STOPWORDS] or words
    title = " ".join(w[:1].upper() + w[1:] for w in picked[:6])[:80] or "Recipe"
    return {"title": title, "name": _unique(slugify(title), {r["name"] for r in list_all()}),
            "prompt": clean, "tools": sorted(set(tools))}


def list_all() -> list[dict]:
    with _LOCK:
        return _load()["recipes"]


def get(name: str) -> dict | None:
    key = str(name or "").strip().lower()
    return next((r for r in list_all() if r["name"] == key), None)


def find_prompt(prompt: str) -> dict | None:
    h = prompt_hash(prompt)
    return next((r for r in list_all() if prompt_hash(r["prompt"]) == h), None)


def save(prompt: str, tools: list[str] | None = None, name: str | None = None,
         title: str | None = None) -> dict:
    """Store a recipe and return it. The same prompt twice returns the first one.
    Raises ValueError when the prompt is empty or too long, or the list is full."""
    prompt = str(prompt or "").strip()
    if not prompt:
        raise ValueError("a recipe needs a prompt")
    if len(prompt) > MAX_PROMPT or len(redact(prompt)) > MAX_PROMPT:
        raise ValueError(f"a recipe prompt can be at most {MAX_PROMPT} characters")
    with _LOCK:
        data = _load()
        old = find_prompt(prompt)
        if old:
            return old
        if len(data["recipes"]) >= MAX_RECIPES:
            raise ValueError(f"you already have {MAX_RECIPES} recipes: remove one first")
        s = suggest(prompt, tools or [])
        taken = {r["name"] for r in data["recipes"]}
        rec = redact_obj({
            "name": _unique(slugify(name or s["name"]), taken),
            "title": (str(title or "").strip() or s["title"])[:80],
            "prompt": s["prompt"], "tools": s["tools"],
            "created": time.time(), "last_run": None, "runs": 0})
        data["recipes"].append(rec)
        _write(data)
        return rec


def delete(name: str) -> bool:
    key = str(name or "").strip().lower()
    with _LOCK:
        data = _load()
        kept = [r for r in data["recipes"] if r["name"] != key]
        if len(kept) == len(data["recipes"]):
            return False
        data["recipes"] = kept
        _write(data)
        return True


def record_run(name: str) -> None:
    with _LOCK:
        data = _load()
        for r in data["recipes"]:
            if r["name"] == name:
                r["runs"] = int(r.get("runs") or 0) + 1
                r["last_run"] = time.time()
                _write(data)
                return


def claim_offer(prompt: str) -> bool:
    """True when this prompt may be offered now; that uses up this window's one offer."""
    with _LOCK:
        data = _load()
        now = time.time()
        if (now - float(data["last_offer"] or 0) < OFFER_EVERY_S
                or len(data["recipes"]) >= MAX_RECIPES
                or prompt_hash(prompt) in data["declined"] or find_prompt(prompt)):
            return False
        data["last_offer"] = now
        _write(data)
        return True


def decline(prompt: str) -> None:
    """You said No: never offer this prompt again."""
    with _LOCK:
        data = _load()
        h = prompt_hash(prompt)
        if h not in data["declined"]:
            data["declined"] = (data["declined"] + [h])[-MAX_DECLINED:]
            _write(data)


class Turn:
    """Watches one chat turn's messages: which tools ran, and how it ended."""

    def __init__(self):
        self.tools: set[str] = set()
        self.done: dict | None = None

    def see(self, msg: dict) -> None:
        if msg.get("type") == "done":
            self.done = msg
        elif msg.get("type") == "event" and msg["event"].get("type") == "tool_call":
            tool = (msg["event"].get("data") or {}).get("tool")
            if tool:
                self.tools.add(str(tool))
