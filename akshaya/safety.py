"""Broad read, careful write: which folders and files Akshaya may read at all.

Akshaya reads only inside the roots you allow (config [files] roots) and never
touches secrets, keys, browser profiles or password stores, even inside a root.
"""

from __future__ import annotations

import fnmatch
import os
from pathlib import Path

# Directory names skipped everywhere (secrets, caches, dependencies, VCS internals).
DENY_DIRS = {
    ".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".password-store", ".git",
    "appdata", "application data", "local settings",
    "node_modules", ".venv", "venv", "env", "__pycache__", ".tox", ".mypy_cache",
    ".pytest_cache", ".next", ".nuxt", "dist", "build", "target", ".gradle", ".idea",
    ".vscode", "bower_components", "site-packages", ".cache", ".akshaya", "$recycle.bin",
    "keepass", "1password", "bitwarden",
}

# Path fragments that mark browser profiles and credential stores.
DENY_FRAGMENTS = (
    "google/chrome", "microsoft/edge", "mozilla/firefox", "bravesoftware", "opera software",
    "/microsoft/credentials", "/microsoft/protect",
)

# File patterns never read (matched on the lower-cased file name).
DENY_FILES = (
    ".env", ".env.*", "*.env", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore",
    "id_rsa*", "id_ed25519*", "id_ecdsa*", "*.kdbx", "*.kdb", "*.agilekeychain",
    "credentials*.json", "client_secret*.json", "token*.json", "*.sqlite3", "*.db",
    "*secret*", "*password*", ".netrc", ".npmrc", ".pypirc", "*.ovpn", "wallet.dat",
)


def expand(p: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(p))).resolve()


def is_denied_dir(path: Path) -> bool:
    name = path.name.lower()
    if name in DENY_DIRS:
        return True
    norm = str(path).replace("\\", "/").lower()
    return any(f in norm for f in DENY_FRAGMENTS)


def is_denied_name(path: Path) -> bool:
    name = path.name.lower()
    return any(fnmatch.fnmatch(name, pat) for pat in DENY_FILES)


def is_denied_file(path: Path) -> bool:
    """Name is a secret pattern, or any folder on the full path is denied."""
    return is_denied_name(path) or any(is_denied_dir(parent) for parent in path.parents)


def within_roots(path: Path, roots: list[Path]) -> bool:
    try:
        rp = path.resolve()
    except OSError:
        return False
    return any(rp == r or r in rp.parents for r in roots)


def can_read(path: Path, roots: list[Path]) -> bool:
    return within_roots(path, roots) and not is_denied_file(path)


def walk(root: Path, max_depth: int = 12):
    """Yield (dirpath, filenames) under root, pruning denied dirs and symlink loops."""
    root_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        d = Path(dirpath)
        if len(d.parts) - root_depth >= max_depth:
            dirnames[:] = []
        dirnames[:] = [n for n in dirnames if not is_denied_dir(d / n)
                       and not (d / n).is_symlink()]
        yield d, dirnames, filenames
