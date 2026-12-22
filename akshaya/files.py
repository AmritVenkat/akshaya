"""Local file index: search your files by meaning ("where's the auth code?").

  * only allowed roots, never secrets (akshaya/safety.py)
  * re-indexes only files whose size or mtime changed
  * text is redacted before it is stored
  * embeddings come from a local Ollama model, so file text never leaves the laptop
  * keyword search (SQLite FTS5) works even without the embedding model
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable

import httpx
import numpy as np

from akshaya.redact import redact
from akshaya.safety import expand, is_denied_name, walk

TEXT_EXT = {
    ".md", ".txt", ".rst", ".py", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".java", ".kt", ".c",
    ".h", ".cpp", ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".swift", ".dart", ".html",
    ".css", ".scss", ".vue", ".svelte", ".sql", ".sh", ".ps1", ".yaml", ".yml", ".toml",
    ".ini", ".cfg", ".json", ".csv", ".tex",
}
DOC_EXT = {".pdf", ".docx"}
MAX_TEXT_BYTES = 512 * 1024
MAX_DOC_BYTES = 20 * 1024 * 1024
MAX_PDF_PAGES = 80
MAX_FILES = 25000
CHUNK = 1200
OVERLAP = 200

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    path      TEXT PRIMARY KEY,
    mtime     REAL NOT NULL,
    size      INTEGER NOT NULL,
    indexed_t REAL NOT NULL,
    chunks    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL,
    n    INTEGER NOT NULL,
    text TEXT NOT NULL,
    emb  BLOB
);
CREATE INDEX IF NOT EXISTS idx_chunks_path ON chunks(path);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(text, content='chunks', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
  INSERT INTO chunks_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
  INSERT INTO chunks_fts(chunks_fts, rowid, text) VALUES('delete', old.id, old.text);
END;
"""

Progress = Callable[[str], None]


def read_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        pages = []
        for i, page in enumerate(reader.pages):
            if i >= MAX_PDF_PAGES:
                break
            pages.append(page.extract_text() or "")
        return "\n".join(pages)
    if ext == ".docx":
        import zipfile
        import re

        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml").decode("utf-8", errors="ignore")
        xml = re.sub(r"</w:p>", "\n", xml)
        return re.sub(r"<[^>]+>", "", xml)
    return path.read_text(encoding="utf-8", errors="ignore")


def chunk_text(text: str) -> list[str]:
    text = text.replace("\r\n", "\n")
    out, i = [], 0
    while i < len(text):
        piece = text[i:i + CHUNK].strip()
        if piece:
            out.append(piece)
        i += CHUNK - OVERLAP
    return out


class FileIndex:
    def __init__(self, db: sqlite3.Connection, lock: threading.Lock, roots: list[str],
                 ollama_url: str, embed_model: str):
        self._db = db
        self._lock = lock
        self.roots = [expand(r) for r in roots]
        self.ollama_url = ollama_url.rstrip("/")
        self.embed_model = embed_model
        self._matrix: np.ndarray | None = None
        self._ids: list[int] = []
        with self._lock, self._db:
            self._db.executescript(_SCHEMA)

    # ---- embeddings ----------------------------------------------------

    enabled = True   # False while the local model is off: search falls back to keywords

    def embed(self, texts: list[str]) -> list[list[float]] | None:
        if not self.enabled:
            return None
        try:
            r = httpx.post(f"{self.ollama_url}/api/embed",
                           json={"model": self.embed_model, "input": texts, "keep_alive": "2m"},
                           timeout=120)
            if r.status_code != 200:
                return None
            return r.json().get("embeddings")
        except httpx.HTTPError:
            return None

    def embeddings_available(self) -> bool:
        return self.embed(["ping"]) is not None

    # ---- indexing ------------------------------------------------------

    def candidates(self) -> dict[str, os.stat_result]:
        out: dict[str, os.stat_result] = {}
        for root in self.roots:
            if not root.is_dir():
                continue
            for d, _, filenames in walk(root):
                for name in filenames:
                    p = d / name
                    ext = p.suffix.lower()
                    if ext not in TEXT_EXT and ext not in DOC_EXT:
                        continue
                    if is_denied_name(p):  # walk() already pruned denied folders
                        continue
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    limit = MAX_DOC_BYTES if ext in DOC_EXT else MAX_TEXT_BYTES
                    if st.st_size == 0 or st.st_size > limit:
                        continue
                    out[str(p)] = st
                    if len(out) >= MAX_FILES:
                        return out
        return out

    def index(self, full: bool = False, progress: Progress | None = None) -> dict:
        progress = progress or (lambda s: None)
        started = time.time()
        cands = self.candidates()
        with self._lock:
            known = {r[0]: (r[1], r[2]) for r in
                     self._db.execute("SELECT path, mtime, size FROM files").fetchall()}
        removed = [p for p in known if p not in cands]
        todo = [p for p, st in cands.items()
                if full or known.get(p) != (st.st_mtime, st.st_size)]
        progress(f"{len(cands)} files in scope, {len(todo)} new or changed, {len(removed)} gone")

        with self._lock, self._db:
            for p in removed:
                self._db.execute("DELETE FROM chunks WHERE path=?", (p,))
                self._db.execute("DELETE FROM files WHERE path=?", (p,))

        use_emb = self.embeddings_available()
        if not use_emb:
            progress(f"embedding model {self.embed_model!r} not available: keyword search only. "
                     f"For search by meaning run: ollama pull {self.embed_model}")
        n_chunks = 0
        errors = 0
        for i, p in enumerate(todo, 1):
            path = Path(p)
            try:
                text = redact(read_text(path))
            except Exception:
                errors += 1
                continue
            chunks = chunk_text(text)[:200]
            embs = None
            if use_emb and chunks:
                embs = []
                for j in range(0, len(chunks), 16):
                    batch = self.embed([f"{path.name}\n{c}" for c in chunks[j:j + 16]])
                    if batch is None:
                        embs = None
                        break
                    embs.extend(batch)
            st = cands[p]
            with self._lock, self._db:
                self._db.execute("DELETE FROM chunks WHERE path=?", (p,))
                for n, c in enumerate(chunks):
                    blob = (np.asarray(embs[n], dtype=np.float32).tobytes()
                            if embs else None)
                    self._db.execute("INSERT INTO chunks (path, n, text, emb) VALUES (?,?,?,?)",
                                     (p, n, c, blob))
                self._db.execute(
                    "INSERT INTO files (path, mtime, size, indexed_t, chunks) VALUES (?,?,?,?,?)"
                    " ON CONFLICT(path) DO UPDATE SET mtime=excluded.mtime, size=excluded.size,"
                    " indexed_t=excluded.indexed_t, chunks=excluded.chunks",
                    (p, st.st_mtime, st.st_size, time.time(), len(chunks)))
            n_chunks += len(chunks)
            if i % 50 == 0:
                progress(f"indexed {i}/{len(todo)} files")
        self._matrix = None
        return {"in_scope": len(cands), "indexed": len(todo) - errors, "removed": len(removed),
                "chunks": n_chunks, "errors": errors, "embeddings": use_emb,
                "seconds": round(time.time() - started, 1)}

    def stats(self) -> dict:
        with self._lock:
            f = self._db.execute("SELECT COUNT(*), COALESCE(SUM(chunks),0), MAX(indexed_t)"
                                 " FROM files").fetchone()
            e = self._db.execute("SELECT COUNT(*) FROM chunks WHERE emb IS NOT NULL").fetchone()
        return {"files": f[0], "chunks": f[1], "last_indexed": f[2], "embedded_chunks": e[0],
                "roots": [str(r) for r in self.roots]}

    # ---- search --------------------------------------------------------

    def _load_matrix(self) -> None:
        with self._lock:
            rows = self._db.execute("SELECT id, emb FROM chunks WHERE emb IS NOT NULL").fetchall()
        if not rows:
            self._matrix, self._ids = np.zeros((0, 1), dtype=np.float32), []
            return
        vecs = [np.frombuffer(r[1], dtype=np.float32) for r in rows]
        dim = max({len(v) for v in vecs}, key=lambda d: sum(len(v) == d for v in vecs))
        keep = [i for i, v in enumerate(vecs) if len(v) == dim]  # drop old-model rows
        rows = [rows[i] for i in keep]
        m = np.vstack([vecs[i] for i in keep])
        norms = np.linalg.norm(m, axis=1, keepdims=True)
        norms[norms == 0] = 1
        self._matrix, self._ids = m / norms, [r[0] for r in rows]

    _GENERIC = {"find", "where", "what", "which", "show", "open", "the", "and", "for", "from",
                "about", "with", "file", "files", "folder", "folders", "doc", "docs", "document",
                "documents", "pdf", "pdfs", "notes", "note", "is", "are", "did", "put", "a", "an",
                "my", "me", "of", "in", "on", "to", "do", "i", "look", "up", "search", "all"}

    def find_names(self, query: str, k: int = 8) -> list[str]:
        """Indexed files whose NAME (or folder) matches the question: 'find my OS notes'
        finds 'OS unit 3 notes.pdf'. Short words like OS must match a whole word."""
        words = [w for w in re.split(r"[^a-z0-9]+", query.lower()) if w]
        key = [w for w in words if w not in self._GENERIC]
        soft = [w for w in words if w in ("notes", "note", "pdf", "slides", "assignment")]
        if not key:
            return []
        with self._lock:
            paths = [r[0] for r in self._db.execute("SELECT path FROM files").fetchall()]
        scored = []
        for p in paths:
            pp = Path(p)
            name_tok = set(re.split(r"[^a-z0-9]+", pp.stem.lower()))
            dir_tok = set(re.split(r"[^a-z0-9]+", pp.parent.name.lower()))

            def hit(w, toks):
                return w in toks or (len(w) >= 4 and any(t.startswith(w) for t in toks))
            s = sum(2 if hit(w, name_tok) else 1 if hit(w, dir_tok) else 0 for w in key)
            if not s:
                continue
            s += sum(0.5 for w in soft if hit(w, name_tok) or pp.suffix.lower() == "." + w)
            scored.append((s, p))
        scored.sort(key=lambda x: -x[0])
        return [p for _, p in scored[:k]]

    def search(self, query: str, k: int = 5) -> list[dict]:
        scores: dict[int, float] = {}
        # keyword part (always available)
        terms = [t for t in "".join(c if c.isalnum() else " " for c in query).split() if len(t) > 2]
        if terms:
            fts = " OR ".join(f'"{t}"' for t in terms)
            with self._lock:
                try:
                    rows = self._db.execute(
                        "SELECT rowid, bm25(chunks_fts) FROM chunks_fts WHERE chunks_fts MATCH ?"
                        " ORDER BY bm25(chunks_fts) LIMIT 50", (fts,)).fetchall()
                except sqlite3.OperationalError:
                    rows = []
            for rank, (cid, _) in enumerate(rows):
                scores[cid] = scores.get(cid, 0) + 0.5 / (1 + rank)
        # meaning part
        if self._matrix is None:
            self._load_matrix()
        matrix, ids = self._matrix, self._ids  # the indexer may reset these meanwhile
        if ids and matrix is not None:
            q = self.embed([query])
            if q and len(q[0]) == matrix.shape[1]:  # embed model changed: keyword only
                v = np.asarray(q[0], dtype=np.float32)
                v /= (np.linalg.norm(v) or 1)
                sims = matrix @ v
                top = np.argsort(-sims)[:50]
                for idx in top:
                    cid = ids[int(idx)]
                    scores[cid] = scores.get(cid, 0) + float(sims[idx])
        if not scores:
            return []
        best = sorted(scores.items(), key=lambda x: -x[1])
        out, seen_paths = [], set()
        with self._lock:
            for cid, score in best:
                row = self._db.execute("SELECT path, n, text FROM chunks WHERE id=?",
                                       (cid,)).fetchone()
                if not row or row[0] in seen_paths:
                    continue
                seen_paths.add(row[0])
                out.append({"path": row[0], "chunk": row[1], "score": round(score, 3),
                            "text": row[2]})
                if len(out) >= k:
                    break
        return out
