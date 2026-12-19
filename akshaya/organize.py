"""Tidy a folder: "organize my Downloads" sorts the loose files into subfolders by type.

Nothing moves until you say Yes. `plan()` only looks (names, sizes, times) and never reads
file contents; the plan becomes an Approvals card that shows every move. After a Yes,
`actions.execute` calls `apply()`, which moves only files that still match the plan, never
overwrites anything, and writes an undo log to ~/.akshaya/undo/. "undo the last organize"
makes a second card that moves everything back.

Only folders in your home are allowed, never ~/.akshaya, AppData, system folders or
secret folders (.ssh and friends), and only the top level of the folder is touched.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from akshaya import config
from akshaya.safety import is_denied_dir, is_denied_name

KNOWN = {"downloads": "Downloads", "download": "Downloads", "desktop": "Desktop",
         "documents": "Documents", "docs": "Documents", "pictures": "Pictures",
         "photos": "Pictures", "videos": "Videos", "music": "Music"}

GROUPS = {
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".heic", ".ico", ".tif", ".tiff"},
    "PDFs": {".pdf"},
    "Documents": {".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".epub"},
    "Spreadsheets": {".xls", ".xlsx", ".csv", ".ods"},
    "Slides": {".ppt", ".pptx", ".odp", ".key"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz"},
    "Installers": {".exe", ".msi", ".msix", ".appx", ".dmg", ".apk", ".iso"},
    "Code": {".py", ".js", ".ts", ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs", ".ipynb",
             ".html", ".css", ".json", ".xml", ".yaml", ".yml", ".sql", ".sh", ".ps1"},
    "Audio": {".mp3", ".wav", ".m4a", ".flac", ".ogg", ".aac"},
    "Video": {".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv"},
    "Fonts": {".ttf", ".otf", ".woff", ".woff2"},
}
SKIP_EXT = {".crdownload", ".part", ".partial", ".tmp", ".download", ".lnk", ".url", ".ini"}
FRESH_S = 120          # a file changed in the last 2 minutes may still be downloading
MAX_MOVES = 2000

ORGANIZE_INTENT = re.compile(
    r"\b(organi[sz]e|tidy( up)?|clean ?up|sort( out)?|declutter)\b.{0,30}?"
    r"\b(my |the )?(?P<where>downloads?|desktop|documents|docs|pictures|photos|videos|music)\b",
    re.I)
UNDO_INTENT = re.compile(r"^\s*(please\s+)?undo (the |my )?(last )?(organi[sz]e|tidy|clean ?up|"
                         r"file moves?|moves?)\b", re.I)


class OrganizeError(Exception):
    pass


def resolve(where: str) -> Path:
    """A spoken folder name ("downloads") or a path, checked to be safe to tidy."""
    home = Path.home().resolve()
    name = KNOWN.get(str(where).strip().lower())
    p = (home / name) if name else Path(os.path.expanduser(str(where)))
    if name and not p.is_dir():                         # OneDrive moves Desktop/Documents
        alt = home / "OneDrive" / name
        p = alt if alt.is_dir() else p
    p = p.resolve()
    if not p.is_dir():
        raise OrganizeError(f"I can't find the folder {where}.")
    if not p.is_relative_to(home) or p == home:
        raise OrganizeError("I only tidy folders inside your home folder, not the home folder itself.")
    for bad in (config.home().resolve(), home / "AppData"):
        if p.is_relative_to(bad):
            raise OrganizeError("That folder is off limits.")
    rel = p.relative_to(home).parts                     # only what is below your home
    if any(is_denied_dir(home.joinpath(*rel[:i + 1])) for i in range(len(rel))):
        raise OrganizeError("That folder is off limits.")
    return p


def group_of(name: str) -> str:
    ext = Path(name).suffix.lower()
    for g, exts in GROUPS.items():
        if ext in exts:
            return g
    return "Other"


def plan(folder: Path, now: float | None = None) -> dict:
    """Which top-level files go where. Reads names and sizes only."""
    now = now or time.time()
    folder = Path(folder)
    taken = {c.name.lower() for c in folder.iterdir()}
    moves, skipped, counts = [], 0, {}
    for f in sorted(folder.iterdir(), key=lambda x: x.name.lower()):
        if not f.is_file() or f.name.startswith(".") or f.is_symlink():
            continue
        try:
            st = f.stat()
        except OSError:
            continue
        if (f.suffix.lower() in SKIP_EXT or is_denied_name(f) or now - st.st_mtime < FRESH_S
                or f.name.lower() == "desktop.ini"):
            skipped += 1
            continue
        g = group_of(f.name)
        if g.lower() in taken and not (folder / g).is_dir():
            g = f"{g} (sorted)"                         # a FILE already has that name
        dest = f"{g}/{f.name}"
        moves.append({"from": f.name, "to": dest, "size": st.st_size, "mtime": st.st_mtime})
        counts[g] = counts.get(g, 0) + 1
        if len(moves) >= MAX_MOVES:
            break
    return {"folder": str(folder), "moves": moves, "counts": counts, "skipped": skipped}


def describe(p: dict) -> str:
    """One line for cards and chat: 'Move 42 files in Downloads into PDFs 12, Images 9, ...'"""
    n = len(p["moves"])
    parts = ", ".join(f"{g} {c}" for g, c in sorted(p["counts"].items(), key=lambda x: -x[1]))
    return f"Move {n} file{'s' if n != 1 else ''} in {Path(p['folder']).name} into folders: {parts}"


def _free(dest: Path) -> Path:
    n, out = 1, dest
    while out.exists():
        out = dest.with_name(f"{dest.stem} ({n}){dest.suffix}")
        n += 1
    return out


def undo_dir() -> Path:
    d = config.home() / "undo"
    d.mkdir(parents=True, exist_ok=True)
    return d


def apply(p: dict) -> dict:
    """Do the approved moves. Skips files that changed or vanished since the preview."""
    folder = resolve(p["folder"])
    done, skipped = [], []
    for m in p["moves"]:
        src = folder / m["from"]
        if "/" in m["from"] or "\\" in m["from"] or m["to"].count("/") != 1:
            skipped.append(m["from"])
            continue
        try:
            st = src.stat()
        except OSError:
            skipped.append(m["from"])
            continue
        if not src.is_file() or st.st_size != m["size"] or abs(st.st_mtime - m["mtime"]) > 2:
            skipped.append(m["from"])
            continue
        dest = (folder / m["to"]).resolve()
        if dest.parent.parent != folder:
            skipped.append(m["from"])
            continue
        dest.parent.mkdir(exist_ok=True)
        dest = _free(dest)
        try:
            os.rename(src, dest)
        except OSError:
            skipped.append(m["from"])
            continue
        done.append({"from": str(src), "to": str(dest)})
    log = undo_dir() / f"organize-{time.strftime('%Y%m%d-%H%M%S')}.json"
    log.write_text(json.dumps({"folder": str(folder), "moves": done}, indent=1), encoding="utf-8")
    return {"moved": len(done), "skipped": skipped, "undo": str(log)}


def last_undo() -> Path | None:
    logs = sorted(undo_dir().glob("organize-*.json"))
    return logs[-1] if logs else None


def undo(log_path: str) -> dict:
    """Move files back from an undo log. Never overwrites; empty group folders are removed."""
    log = Path(log_path).resolve()
    if not log.is_relative_to(undo_dir().resolve()) or not log.is_file():
        raise OrganizeError("That undo log is not mine.")
    data = json.loads(log.read_text(encoding="utf-8"))
    folder = resolve(data["folder"])
    back, skipped, parents = 0, [], set()
    for m in reversed(data["moves"]):
        src, dest = Path(m["to"]), Path(m["from"])
        if src.resolve().parent.parent != folder or dest.resolve().parent != folder:
            skipped.append(src.name)
            continue
        if not src.is_file() or dest.exists():
            skipped.append(src.name)
            continue
        os.rename(src, dest)
        parents.add(src.parent)
        back += 1
    for d in parents:
        try:
            d.rmdir()                                   # only if now empty
        except OSError:
            pass
    log.rename(log.with_suffix(".undone"))
    return {"moved_back": back, "skipped": skipped}
