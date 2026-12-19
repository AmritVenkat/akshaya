"""Repo scanner: finds your git repos and builds a map of what you've built.

Reads only git metadata, file names and README text. It never runs project code.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from akshaya.redact import redact
from akshaya.safety import expand, is_denied_dir, walk

STACK_MARKERS: list[tuple[str, str]] = [
    ("package.json", "Node.js"),
    ("tsconfig.json", "TypeScript"),
    ("next.config.js", "Next.js"), ("next.config.mjs", "Next.js"), ("next.config.ts", "Next.js"),
    ("vite.config.ts", "Vite"), ("vite.config.js", "Vite"),
    ("angular.json", "Angular"),
    ("pyproject.toml", "Python"), ("requirements.txt", "Python"), ("setup.py", "Python"),
    ("manage.py", "Django"),
    ("Cargo.toml", "Rust"),
    ("go.mod", "Go"),
    ("pom.xml", "Java/Maven"), ("build.gradle", "Java/Gradle"), ("build.gradle.kts", "Kotlin"),
    ("pubspec.yaml", "Flutter/Dart"),
    ("Gemfile", "Ruby"),
    ("composer.json", "PHP"),
    ("CMakeLists.txt", "C/C++"), ("Makefile", "Make"),
    ("Dockerfile", "Docker"), ("docker-compose.yml", "Docker Compose"),
    ("Package.swift", "Swift"),
]

PKG_HINTS = {  # dependency name -> label, read from package.json / requirements
    "react": "React", "vue": "Vue", "svelte": "Svelte", "express": "Express",
    "tailwindcss": "Tailwind", "electron": "Electron", "flask": "Flask", "fastapi": "FastAPI",
    "django": "Django", "torch": "PyTorch", "tensorflow": "TensorFlow", "langchain": "LangChain",
    "streamlit": "Streamlit", "mongoose": "MongoDB", "prisma": "Prisma", "firebase": "Firebase",
    "socket.io": "Socket.IO", "openai": "OpenAI API", "groq": "Groq", "pandas": "pandas",
}

_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# A repo's own .git/config can make git run programs (fsmonitor, hooks, filters, gpg...).
# Repos unpacked from a zip keep that config, so Akshaya refuses repos that set any of these
# and also overrides the dangerous settings on every call.
DANGEROUS_CONFIG = re.compile(
    r"^(filter\.|include\.|includeif\.|core\.(fsmonitor|hookspath|pager|editor|sshcommand|"
    r"attributesfile|gitproxy|askpass)|gpg\.|diff\..*\.(textconv|command)|diff\.external|"
    r"credential\.|uploadpack\.|protocol\.)", re.I)

_EMPTY_HOOKS = Path(os.environ.get("TEMP", "/tmp")) / "akshaya-empty-hooks"

SAFE_ARGS = [
    "--no-pager", "--no-optional-locks",
    "-c", "core.fsmonitor=false",
    "-c", "core.untrackedCache=false",
    "-c", "log.showSignature=false",
    "-c", "core.pager=cat",
    "-c", "diff.external=",
]


def _git_dir(path: Path) -> Path | None:
    g = path / ".git"
    if g.is_dir():
        return g
    if g.is_file():  # worktree / submodule: "gitdir: <path>"
        try:
            line = g.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            return None
        if line.startswith("gitdir:"):
            target = Path(line[7:].strip())
            return target if target.is_absolute() else (path / target).resolve()
    return None


def repo_config_is_safe(path: Path) -> tuple[bool, str]:
    """Read the repo's config file as plain text (git config --file runs nothing)."""
    gd = _git_dir(path)
    if gd is None:
        return False, "no git dir"
    files = [gd / "config", gd / "config.worktree"]
    common = gd / "commondir"
    if common.exists():
        try:
            files.append((gd / common.read_text(encoding="utf-8").strip()).resolve() / "config")
        except OSError:
            pass
    for cfg in files:
        if not cfg.exists():
            continue
        try:
            r = subprocess.run(["git", "config", "--file", str(cfg), "--name-only", "--list"],
                               capture_output=True, text=True, timeout=10,
                               creationflags=_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            return False, "could not read config"
        if r.returncode != 0:
            return False, "unreadable config"
        for key in r.stdout.splitlines():
            if DANGEROUS_CONFIG.match(key.strip()):
                return False, f"repo config sets {key.strip()}"
    return True, ""


def _git(path: Path, *args: str, timeout: float = 15) -> str:
    _EMPTY_HOOKS.mkdir(parents=True, exist_ok=True)
    # System config stays on: it is admin-owned and Git for Windows keeps core.autocrlf there.
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}
    cmd = ["git", *SAFE_ARGS, "-c", f"core.hooksPath={_EMPTY_HOOKS}", "-C", str(path), *args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, creationflags=_NO_WINDOW, env=env)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def find_repos(roots: list[str], home_top_level: bool = True, max_depth: int = 5) -> list[Path]:
    found: dict[str, Path] = {}
    for root in roots:
        r = expand(root)
        if not r.is_dir():
            continue
        for d, dirnames, _ in walk(r, max_depth):
            if (d / ".git").exists():
                found[str(d).lower()] = d
                dirnames[:] = []  # don't descend into a repo (submodules aside)
    if home_top_level:
        home = Path.home()
        try:
            for child in home.iterdir():
                if child.is_dir() and not child.name.startswith(".") and not is_denied_dir(child) \
                        and (child / ".git").exists():
                    found[str(child).lower()] = child
        except OSError:
            pass
    return sorted(found.values(), key=lambda p: str(p).lower())


def detect_stack(path: Path) -> list[str]:
    stack: list[str] = []
    for marker, label in STACK_MARKERS:
        if (path / marker).exists() and label not in stack:
            stack.append(label)
    deps = ""
    for f in ("package.json", "requirements.txt", "pyproject.toml"):
        try:
            deps += (path / f).read_text(encoding="utf-8", errors="ignore")[:20000].lower()
        except OSError:
            pass
    for dep, label in PKG_HINTS.items():
        if f'"{dep}"' in deps or f"\n{dep}" in deps or f'"{dep}>' in deps or f"'{dep}" in deps:
            if label not in stack:
                stack.append(label)
    return stack


def scan_repo(path: Path) -> dict:
    ok, why = repo_config_is_safe(path)
    if not ok:
        return {"path": str(path), "name": path.name, "stack": [], "branch": "",
                "remote": "", "last_commit_t": 0.0, "last_commit_msg": f"[skipped: {why}]",
                "commits": 0, "dirty": 0, "todos": 0, "readme": "", "skipped": why}
    log = _git(path, "log", "-1", "--format=%ct%x1f%s")
    t, msg = (log.split("\x1f", 1) + [""])[:2] if log else ("0", "")
    status = _git(path, "status", "--porcelain")
    todos = _git(path, "grep", "-I", "-c", "-E", r"\b(TODO|FIXME)\b")
    todo_n = sum(int(line.rsplit(":", 1)[-1]) for line in todos.splitlines()
                 if line.rsplit(":", 1)[-1].isdigit())
    readme = ""
    for name in ("README.md", "readme.md", "README.txt", "README"):
        f = path / name
        if f.exists():
            readme = f.read_text(encoding="utf-8", errors="ignore")[:600]
            break
    remote = _git(path, "remote", "get-url", "origin")
    if "@" in remote and "://" in remote:  # strip credentials embedded in URLs
        scheme, rest = remote.split("://", 1)
        remote = scheme + "://" + rest.split("@", 1)[-1]
    return {
        "path": str(path),
        "name": path.name,
        "stack": detect_stack(path),
        "branch": _git(path, "rev-parse", "--abbrev-ref", "HEAD"),
        "remote": redact(remote),
        "last_commit_t": float(t or 0),
        "last_commit_msg": redact(msg)[:200],
        "commits": int(_git(path, "rev-list", "--count", "HEAD") or 0),
        "dirty": len([x for x in status.splitlines() if x.strip()]),
        "todos": todo_n,
        "readme": redact(readme),
    }


def project_detail(path: Path, max_todos: int = 15) -> dict:
    """Deeper look for 'what's left in X?': recent commits, branches, TODO lines."""
    ok, why = repo_config_is_safe(path)
    if not ok:
        return {"recent_commits": [], "branches": [], "uncommitted": [], "todos": [],
                "todo_total": 0, "skipped": why}
    commits = _git(path, "log", "-8", "--format=%cr%x1f%s").splitlines()
    branches = _git(path, "branch", "--format=%(refname:short)%x1f%(committerdate:relative)")
    todo_lines = _git(path, "grep", "-I", "-n", "-E", r"\b(TODO|FIXME)\b").splitlines()
    status = _git(path, "status", "--short").splitlines()
    return {
        "recent_commits": [c.replace("\x1f", ": ", 1) for c in commits],
        "branches": [b.replace("\x1f", " (last commit ", 1) + ")" for b in branches.splitlines()],
        "uncommitted": status[:20],
        "todos": [redact(t)[:200] for t in todo_lines[:max_todos]],
        "todo_total": len(todo_lines),
    }
