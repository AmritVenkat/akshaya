"""Your locked folder: marksheets, certificates, resume, ID scans, anything, encrypted.

How it is locked
  * You choose a passcode the first time. It is never stored, logged or written into code:
    scrypt turns it (with a random salt) into a key-encryption key, which wraps a random
    256-bit data key. Only the wrapped data key and the salt are saved (vault/lock.json).
  * Every file is encrypted with AES-256-GCM in 1 MiB chunks (vault/data/<id>.bin). Each
    chunk's nonce and authenticated data carry its number and a last-chunk flag, so a file
    cannot be cut short, reordered or swapped with another without decryption failing.
  * The list of files (names, folders, tags) is encrypted too (vault/index.enc).
  * Unlocking derives the key again; a wrong passcode simply fails to decrypt. After 5 wrong
    tries in a row, each new try waits 30 s, doubling up to 15 min.
  * The data key lives only in the daemon's memory while unlocked, and is dropped on Lock,
    after [vault] auto_lock_minutes without use, or when the daemon stops.
  * Opening a file decrypts a copy into vault/.open/ for your default program; that folder
    is emptied on every lock and every start. Programs and scripts are never opened.
  * Removing a file moves its encrypted blob to vault/.trash (still encrypted).

Amrit never reads vault contents for itself and never sends them anywhere: the file
indexer skips ~/.amrit, and no model tool can reach the vault.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import struct
import threading
import time
import uuid
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from amrit import config

CATEGORIES = ("Marksheets", "Certificates", "Resume", "ID documents", "Projects", "Other")
MAX_BYTES = 500 * 1024 * 1024
CHUNK = 1024 * 1024
MAGIC = b"AKV1"
MIN_PASSCODE = 4
# never opened with their default program from the window (they would run)
RUNNABLE = {".exe", ".bat", ".cmd", ".com", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf",
            ".wsh", ".msi", ".msp", ".lnk", ".scr", ".pif", ".hta", ".cpl", ".reg", ".jar"}
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class VaultError(Exception):
    pass


class Locked(VaultError):
    def __init__(self):
        super().__init__("The vault is locked. Unlock it with your passcode.")


def root() -> Path:
    return config.home() / "vault"


def safe_category(c: str) -> str:
    c = _BAD.sub("", str(c or "")).strip().strip(".")[:40]
    return c or "Other"


def runnable(p: Path) -> bool:
    return p.suffix.lower() in RUNNABLE


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def _unb64(s: str) -> bytes:
    return base64.b64decode(s.encode("ascii"))


class Vault:
    def __init__(self, base: Path | None = None, auto_lock_minutes: float = 10,
                 kdf_n: int = 2 ** 16):
        self.base = (base or root()).resolve()
        self.auto_lock = auto_lock_minutes * 60
        self.kdf_n = kdf_n
        self._lock = threading.Lock()
        self._key: bytes | None = None
        self._used = 0.0
        self._fails = 0
        self._wait_until = 0.0
        self._wipe_open()

    # ---- paths -------------------------------------------------------------

    @property
    def _lock_file(self) -> Path:
        return self.base / "lock.json"

    @property
    def _index_file(self) -> Path:
        return self.base / "index.enc"

    @property
    def _open_dir(self) -> Path:
        return self.base / ".open"

    def _blob(self, item_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{12}", item_id or ""):
            raise VaultError("That file is no longer in the vault.")
        return self.base / "data" / f"{item_id}.bin"

    # ---- lock state ----------------------------------------------------------

    def is_set_up(self) -> bool:
        return self._lock_file.exists()

    def status(self) -> dict:
        self.tick()
        legacy = self.base / "index.json"
        return {"set_up": self.is_set_up(), "unlocked": self._key is not None,
                "wait": max(0, int(self._wait_until - time.time())),
                "auto_lock_minutes": round(self.auto_lock / 60),
                "plain_files": legacy.exists()}

    def tick(self) -> None:
        """Lock after the idle timeout. Called by every operation and by the daemon."""
        if self._key is not None and time.time() - self._used > self.auto_lock:
            self.lock()

    def _kek(self, passcode: str, salt: bytes, n: int) -> bytes:
        return Scrypt(salt=salt, length=32, n=n, r=8, p=1).derive(passcode.encode("utf-8"))

    def setup(self, passcode: str) -> dict:
        """First time: choose the passcode. Moves any files from the old unencrypted vault in."""
        if not isinstance(passcode, str) or len(passcode) < MIN_PASSCODE:
            raise VaultError(f"Use a passcode of at least {MIN_PASSCODE} characters.")
        with self._lock:
            if self.is_set_up():
                raise VaultError("The vault already has a passcode.")
            self.base.mkdir(parents=True, exist_ok=True)
            dek, salt = AESGCM.generate_key(256), os.urandom(16)
            self._save_lock(dek, passcode, salt)
            self._key, self._used = dek, time.time()
            self._write_index([])
            moved = self._adopt_plain()
        return {**self.status(), "moved": moved}

    def _save_lock(self, dek: bytes, passcode: str, salt: bytes) -> None:
        nonce = os.urandom(12)
        # the "akshaya-" labels are bound into every existing vault: never rename them
        wrapped = AESGCM(self._kek(passcode, salt, self.kdf_n)).encrypt(nonce, dek, b"akshaya-vault-dek")
        data = {"v": 1, "kdf": {"name": "scrypt", "salt": _b64(salt), "n": self.kdf_n, "r": 8, "p": 1},
                "dek": {"nonce": _b64(nonce), "ct": _b64(wrapped)}}
        tmp = self._lock_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, self._lock_file)

    def unlock(self, passcode: str) -> dict:
        now = time.time()
        if now < self._wait_until:
            raise VaultError(f"Too many wrong tries. Wait {int(self._wait_until - now) + 1} s.")
        if not self.is_set_up():
            raise VaultError("Set a passcode first.")
        data = json.loads(self._lock_file.read_text(encoding="utf-8"))
        k = data["kdf"]
        try:
            kek = self._kek(str(passcode or ""), _unb64(k["salt"]), int(k["n"]))
            dek = AESGCM(kek).decrypt(_unb64(data["dek"]["nonce"]), _unb64(data["dek"]["ct"]),
                                      b"akshaya-vault-dek")
        except InvalidTag:
            self._fails += 1
            if self._fails >= 5:
                self._wait_until = time.time() + min(900, 30 * 2 ** (self._fails - 5))
            raise VaultError("Wrong passcode.") from None
        self._fails, self._wait_until = 0, 0.0
        self._key, self._used = dek, time.time()
        return self.status()

    def lock(self) -> dict:
        self._key = None
        self._wipe_open()
        return {"set_up": self.is_set_up(), "unlocked": False, "wait": 0,
                "auto_lock_minutes": round(self.auto_lock / 60),
                "plain_files": (self.base / "index.json").exists()}

    def change_passcode(self, old: str, new: str) -> dict:
        if not isinstance(new, str) or len(new) < MIN_PASSCODE:
            raise VaultError(f"Use a passcode of at least {MIN_PASSCODE} characters.")
        self.unlock(old)
        with self._lock:
            self._save_lock(self._key, new, os.urandom(16))
        return self.status()

    def _need(self) -> bytes:
        self.tick()
        if self._key is None:
            raise Locked()
        self._used = time.time()
        return self._key

    def _wipe_open(self) -> None:
        if self._open_dir.exists():
            shutil.rmtree(self._open_dir, ignore_errors=True)

    # ---- encrypted index ---------------------------------------------------------

    def _read_index(self) -> list[dict]:
        key = self._need()
        if not self._index_file.exists():
            return []
        raw = self._index_file.read_bytes()
        try:
            data = AESGCM(key).decrypt(raw[:12], raw[12:], b"akshaya-vault-index")
        except InvalidTag:
            raise VaultError("The vault list is damaged.") from None
        items = json.loads(data.decode("utf-8"))
        return items if isinstance(items, list) else []

    def _write_index(self, items: list[dict]) -> None:
        key = self._need()
        nonce = os.urandom(12)
        ct = AESGCM(key).encrypt(nonce, json.dumps(items, ensure_ascii=False).encode("utf-8"),
                                 b"akshaya-vault-index")
        tmp = self._index_file.with_suffix(".tmp")
        tmp.write_bytes(nonce + ct)
        os.replace(tmp, self._index_file)

    # ---- file encryption -------------------------------------------------------------

    def _encrypt_file(self, key: bytes, item_id: str, src: Path, dest: Path) -> None:
        aes, prefix = AESGCM(key), os.urandom(8)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".tmp")
        with open(src, "rb") as fin, open(tmp, "wb") as fout:
            fout.write(MAGIC + prefix)
            n, chunk = 0, fin.read(CHUNK)
            while True:
                nxt = fin.read(CHUNK) if chunk else b""
                final = not nxt
                aad = item_id.encode() + struct.pack(">IB", n, final)
                ct = aes.encrypt(prefix + struct.pack(">I", n), chunk, aad)
                fout.write(struct.pack(">I", len(ct)) + ct)
                if final:
                    break
                chunk, n = nxt, n + 1
        os.replace(tmp, dest)

    def _decrypt_file(self, key: bytes, item_id: str, src: Path, dest: Path) -> None:
        aes = AESGCM(key)
        with open(src, "rb") as fin, open(dest, "wb") as fout:
            head = fin.read(12)
            if head[:4] != MAGIC:
                raise VaultError("That file is damaged.")
            prefix, n, done = head[4:], 0, False
            while not done:
                ln = fin.read(4)
                if len(ln) != 4:
                    raise VaultError("That file is damaged (cut short).")
                ct = fin.read(struct.unpack(">I", ln)[0])
                for final in (False, True):
                    try:
                        pt = aes.decrypt(prefix + struct.pack(">I", n),
                                         ct, item_id.encode() + struct.pack(">IB", n, final))
                        done = final
                        break
                    except InvalidTag:
                        pt = None
                if pt is None:
                    raise VaultError("That file is damaged or was changed.")
                fout.write(pt)
                n += 1
            if fin.read(1):
                raise VaultError("That file is damaged (extra data).")

    # ---- reads -----------------------------------------------------------------------

    def list(self) -> dict:
        with self._lock:
            items = [i for i in self._read_index() if self._blob(i["id"]).exists()]
        cats = list(CATEGORIES) + sorted({i["category"] for i in items} - set(CATEGORIES))
        items.sort(key=lambda i: i.get("added", ""), reverse=True)   # newest first,
        items.sort(key=lambda i: not i.get("starred"))                  # starred on top
        return {"items": items, "categories": cats,
                "total_bytes": sum(i.get("size", 0) for i in items), **self.status()}

    def open(self, item_id: str) -> Path:
        """Decrypt a copy into vault/.open/<random>/<name> and return its path."""
        with self._lock:
            key = self._need()
            item = next((i for i in self._read_index() if i["id"] == item_id), None)
            blob = self._blob(item_id)
            if not item or not blob.exists():
                raise VaultError("That file is no longer in the vault.")
            folder = self._open_dir / uuid.uuid4().hex[:8]
            folder.mkdir(parents=True)
            dest = folder / (_BAD.sub("_", item["name"])[:150] or "file")
            try:
                self._decrypt_file(key, item_id, blob, dest)
            except Exception:
                dest.unlink(missing_ok=True)
                raise
            return dest

    # ---- writes (all inside ~/.amrit/vault) ---------------------------------------------

    def add(self, paths: list[str], category: str) -> list[dict]:
        cat = safe_category(category)
        added = []
        with self._lock:
            key = self._need()
            items = self._read_index()
            for raw in paths[:100]:
                src = Path(raw)
                if not src.is_file():
                    raise VaultError(f"Not a file: {src.name}")
                if src.resolve().is_relative_to(self.base):
                    raise VaultError(f"{src.name} is already in the vault.")
                size = src.stat().st_size
                if size > MAX_BYTES:
                    raise VaultError(f"{src.name} is over 500 MB.")
                item_id = uuid.uuid4().hex[:12]
                self._encrypt_file(key, item_id, src, self._blob(item_id))
                name = _BAD.sub("_", src.name)[:150] or "file"
                item = {"id": item_id, "name": name, "category": cat,
                        "ext": Path(name).suffix.lower(), "size": size,
                        "added": time.strftime("%Y-%m-%dT%H:%M:%S"),
                        "tags": [], "note": "", "starred": False}
                items.append(item)
                added.append(item)
            self._write_index(items)
        return added

    def update(self, item_id: str, changes: dict) -> dict:
        with self._lock:
            items = self._read_index()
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
                if changes.get("category"):
                    i["category"] = safe_category(changes["category"])
                self._write_index(items)
                return i
        raise VaultError("That file is no longer in the vault.")

    def remove(self, item_id: str) -> dict:
        """Moves the encrypted blob to vault/.trash and drops it from the list."""
        with self._lock:
            items = self._read_index()
            for i in items:
                if i["id"] == item_id:
                    blob = self._blob(item_id)
                    trash = self.base / ".trash"
                    trash.mkdir(parents=True, exist_ok=True)
                    if blob.exists():
                        blob.replace(trash / blob.name)
                    items.remove(i)
                    self._write_index(items)
                    return i
        raise VaultError("That file is no longer in the vault.")

    # ---- the old, unencrypted vault ---------------------------------------------------------

    def _adopt_plain(self) -> int:
        """Encrypt files left by the old plain vault (index.json + category folders), then
        delete the plain copies. Called once, right after the passcode is set."""
        legacy = self.base / "index.json"
        if not legacy.exists():
            return 0
        try:
            old = json.loads(legacy.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = []
        items, moved = self._read_index(), 0
        for o in old if isinstance(old, list) else []:
            src = self.base / str(o.get("file", ""))
            if not (src.is_file() and src.resolve().is_relative_to(self.base)):
                continue
            item_id = uuid.uuid4().hex[:12]
            self._encrypt_file(self._key, item_id, src, self._blob(item_id))
            items.append({"id": item_id, "name": o.get("name") or src.name,
                          "category": safe_category(o.get("category")), "ext": src.suffix.lower(),
                          "size": src.stat().st_size, "added": o.get("added", ""),
                          "tags": o.get("tags", []), "note": o.get("note", ""),
                          "starred": bool(o.get("starred")), **({"title": o["title"]} if o.get("title") else {})})
            src.unlink()
            moved += 1
        self._write_index(items)
        legacy.unlink()
        for d in self.base.iterdir():   # empty category folders from the old layout
            if d.is_dir() and d.name not in ("data", ".trash", ".open"):
                try:
                    d.rmdir()
                except OSError:
                    pass
        return moved
