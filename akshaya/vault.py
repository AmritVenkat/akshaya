"""Your personal file vault: marksheets, certificates, resume, ID scans, anything.

Files are copied into ~/.akshaya/vault/<category>/ with a small index.json beside them.
Akshaya never reads their contents and never sends them anywhere: the file indexer skips
~/.akshaya, and no model tool can reach the vault. Removing a file moves it to
vault/.trash, so a slip of the mouse can be undone from Explorer.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from akshaya import config

CATEGORIES = ("Marksheets", "Certificates", "Resume", "ID documents", "Projects", "Other")
MAX_BYTES = 500 * 1024 * 1024
# never opened with their default program from the window (they would run): shown in Explorer
RUNNABLE = {".exe", ".bat", ".cmd", ".com", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf",
            ".wsh", ".msi", ".msp", ".lnk", ".scr", ".pif", ".hta", ".cpl", ".reg", ".jar"}
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class VaultError(Exception):
    pass


def root() -> Path:
    return config.home() / "vault"


def safe_category(c: str) -> str:
    c = _BAD.sub("", str(c or "")).strip().strip(".")[:40]
    return c or "Other"


class Vault:
    def __init__(self, base: Path | None = None):
        self.base = (base or root()).resolve()
        self._lock = threading.Lock()

    # ---- index -----------------------------------------------------------

    @property
    def _index_file(self) -> Path:
        return self.base / "index.json"

    def _read(self) -> list[dict]:
        try:
            data = json.loads(self._index_file.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _write(self, items: list[dict]) -> None:
        self.base.mkdir(parents=True, exist_ok=True)
        tmp = self._index_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._index_file)

    def _inside(self, p: Path) -> bool:
        try:
            return p.resolve().is_relative_to(self.base)
        except OSError:
            return False

    # ---- reads -----------------------------------------------------------

    def list(self) -> dict:
        with self._lock:
            items = [i for i in self._read() if (self.base / i["file"]).exists()]
        cats = list(CATEGORIES) + sorted({i["category"] for i in items} - set(CATEGORIES))
        items.sort(key=lambda i: i.get("added", ""), reverse=True)   # newest first,
        items.sort(key=lambda i: not i.get("starred"))                  # starred on top
        return {"items": items, "categories": cats,
                "total_bytes": sum(i.get("size", 0) for i in items)}

    def path(self, item_id: str) -> Path:
        with self._lock:
            for i in self._read():
                if i["id"] == item_id:
                    p = (self.base / i["file"]).resolve()
                    if self._inside(p) and p.exists():
                        return p
        raise VaultError("That file is no longer in the vault.")

    # ---- writes (all inside ~/.akshaya/vault) ------------------------------

    def add(self, paths: list[str], category: str) -> list[dict]:
        cat = safe_category(category)
        added = []
        with self._lock:
            items = self._read()
            folder = self.base / cat
            folder.mkdir(parents=True, exist_ok=True)
            for raw in paths[:100]:
                src = Path(raw)
                if not src.is_file():
                    raise VaultError(f"Not a file: {src.name}")
                if self._inside(src):
                    raise VaultError(f"{src.name} is already in the vault.")
                size = src.stat().st_size
                if size > MAX_BYTES:
                    raise VaultError(f"{src.name} is over 500 MB.")
                name = _BAD.sub("_", src.name)[:150] or "file"
                dest = folder / name
                n = 1
                while dest.exists():
                    dest = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
                    n += 1
                shutil.copy2(src, dest)
                item = {"id": uuid.uuid4().hex[:12], "name": dest.name,
                        "file": dest.relative_to(self.base).as_posix(), "category": cat,
                        "ext": dest.suffix.lower(), "size": size,
                        "added": time.strftime("%Y-%m-%dT%H:%M:%S"),
                        "tags": [], "note": "", "starred": False}
                items.append(item)
                added.append(item)
            self._write(items)
        return added

    def update(self, item_id: str, changes: dict) -> dict:
        with self._lock:
            items = self._read()
            for i in items:
                if i["id"] != item_id:
                    continue
                if "tags" in changes and isinstance(changes["tags"], list):
                    i["tags"] = [str(t).strip()[:30] for t in changes["tags"][:20] if str(t).strip()]
                if "note" in changes:
                    i["note"] = str(changes["note"])[:500]
                if "starred" in changes:
                    i["starred"] = bool(changes["starred"])
                if changes.get("name"):
                    i["title"] = str(changes["name"]).strip()[:150]
                if changes.get("category") and safe_category(changes["category"]) != i["category"]:
                    cat = safe_category(changes["category"])
                    src = self.base / i["file"]
                    (self.base / cat).mkdir(parents=True, exist_ok=True)
                    dest = self.base / cat / src.name
                    n = 1
                    while dest.exists():
                        dest = self.base / cat / f"{src.stem} ({n}){src.suffix}"
                        n += 1
                    src.replace(dest)
                    i["file"], i["category"] = dest.relative_to(self.base).as_posix(), cat
                self._write(items)
                return i
        raise VaultError("That file is no longer in the vault.")

    def remove(self, item_id: str) -> dict:
        """Moves the file to vault/.trash (recoverable) and drops it from the list."""
        with self._lock:
            items = self._read()
            for i in items:
                if i["id"] == item_id:
                    src = self.base / i["file"]
                    trash = self.base / ".trash"
                    trash.mkdir(parents=True, exist_ok=True)
                    if src.exists():
                        src.replace(trash / f"{i['id']}-{src.name}")
                    items.remove(i)
                    self._write(items)
                    return i
        raise VaultError("That file is no longer in the vault.")


def runnable(p: Path) -> bool:
    return p.suffix.lower() in RUNNABLE
