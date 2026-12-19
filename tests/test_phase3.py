import asyncio
import subprocess
from pathlib import Path

from akshaya import config
from akshaya.agent import Agent
from akshaya.events import EventLog
from akshaya.files import FileIndex
from akshaya.keys import KeyStore
from akshaya.memory import Memory
from akshaya.projects import find_repos, scan_repo
from akshaya.router import Router
from akshaya.safety import is_denied_file
from tests.fakes import DictBackend, FakeLocal, ScriptedCloud

DEAD_OLLAMA = "http://127.0.0.1:9"  # nothing listens: embeddings unavailable


def make():
    config.ensure_home()
    log = EventLog(config.db_path(), config.logs_dir())
    return log, Memory(log._db, log._lock)


def test_facts_and_context():
    log, mem = make()
    fid = mem.add_fact("goal", "Win a hackathon")
    mem.add_fact("skill", "Python with key=gsk_" + "a" * 30)
    facts = mem.facts()
    assert facts[0]["id"] == fid
    assert "gsk_" not in str(facts)  # redacted
    assert "[goal] Win a hackathon" in mem.context_block()
    assert mem.remove_fact(fid)


def test_denied_files():
    for name in [".env", "id_rsa", "server.pem", "client_secret_123.json", "my-passwords.txt",
                 "credentials.json", "akshaya.sqlite3"]:
        assert is_denied_file(Path("C:/x") / name), name
    assert is_denied_file(Path("C:/u/.ssh/config"))
    assert is_denied_file(Path("C:/p/node_modules/a/index.js"))
    assert not is_denied_file(Path("C:/p/src/auth.py"))


def test_file_index_keyword_search(tmp_path):
    root = tmp_path / "docs"
    (root / "src").mkdir(parents=True)
    (root / "src" / "auth.py").write_text("def login(user):\n    # check the jwt token\n")
    (root / "notes.md").write_text("Hackathon rules: teams of four, submit by Friday.")
    (root / ".env").write_text("API_KEY=supersecret")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "x.js").write_text("login login login")
    log, _ = make()
    idx = FileIndex(log._db, log._lock, [str(root)], DEAD_OLLAMA, "none")
    res = idx.index()
    assert res["indexed"] == 2 and res["embeddings"] is False
    hits = idx.search("where is the login code")
    assert hits and hits[0]["path"].endswith("auth.py")
    assert all(".env" not in h["path"] and "node_modules" not in h["path"] for h in hits)
    # incremental: nothing changed, nothing re-indexed
    assert idx.index()["indexed"] == 0
    (root / "notes.md").unlink()
    assert idx.index()["removed"] == 1


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def test_repo_scan(tmp_path):
    repo = tmp_path / "Projects" / "chat-app"
    repo.mkdir(parents=True)
    (repo / "package.json").write_text('{"dependencies": {"react": "18", "socket.io": "4"}}')
    (repo / "server.js").write_text("// TODO: add rooms\n")
    _git(repo, "init", "-q")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "add", ".")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "first")
    (repo / "wip.txt").write_text("x")
    repos = find_repos([str(tmp_path / "Projects")], home_top_level=False)
    assert repos == [repo]
    info = scan_repo(repo)
    assert info["name"] == "chat-app"
    assert {"Node.js", "React", "Socket.IO"} <= set(info["stack"])
    assert info["todos"] == 1 and info["dirty"] == 1 and info["commits"] == 1
    _, mem = make()
    mem.upsert_project(info)
    assert mem.find_projects("what's left in my chat app?")[0]["name"] == "chat-app"


def _agent(tmp_path, files_root=None):
    log, mem = make()
    ks = KeyStore(config.db_path(), DictBackend())
    ks.add("groq", "g1", "s1")
    clients = {"groq": ScriptedCloud("groq", {}), "ollama": FakeLocal()}
    router = Router(config.load(), log, ks, clients)
    idx = None
    if files_root:
        idx = FileIndex(log._db, log._lock, [str(files_root)], DEAD_OLLAMA, "none")
        idx.index()
    return Agent(log, router, mem, idx), clients, mem


def _chat(agent, text):
    out = []

    async def send(m):
        out.append(m)

    asyncio.run(agent.chat([{"role": "user", "content": text}], "you", send))
    return out


def test_remember_shortcut(tmp_path):
    agent, clients, mem = _agent(tmp_path)
    out = _chat(agent, "remember that my gym days are Mon/Wed/Fri")
    assert out[-1]["type"] == "done"
    assert mem.facts()[0]["text"] == "my gym days are Mon/Wed/Fri"
    assert clients["groq"].calls == []


def test_file_question_stays_local(tmp_path):
    root = tmp_path / "f"
    root.mkdir()
    (root / "rules.md").write_text("Hackathon rules PDF summary: teams of four.")
    agent, clients, _ = _agent(tmp_path, root)
    out = _chat(agent, "where are the hackathon rules?")
    types = [m["event"]["type"] for m in out if m["type"] == "event"]
    assert "file_read" in types
    assert clients["groq"].calls == []  # file content -> local model only
    assert clients["ollama"].calls == 1


def test_normal_question_uses_cloud(tmp_path):
    agent, clients, _ = _agent(tmp_path)
    _chat(agent, "explain recursion briefly")
    assert clients["groq"].calls == ["s1"]


def test_keys_import_moves_to_keyring_and_deletes(monkeypatch):
    import akshaya.cli as cli
    from akshaya.keys import KeyStore as RealKS

    backend = DictBackend()
    monkeypatch.setattr(cli, "_keystore", lambda: RealKS(config.db_path(), backend))
    config.ensure_home()
    f = cli.key_import_path()
    assert cli.keys_import(None) == 0 and f.exists()  # creates template
    f.write_text('[groq]\ngroq1 = "gsk_abc"\ngroq2 = ""\n[weird]\nx = "y"\n', encoding="utf-8")
    assert cli.keys_import(None) == 0
    assert not f.exists()
    assert backend.get_password("akshaya-agent", "groq:groq1") == "gsk_abc"
    assert backend.get_password("akshaya-agent", "groq:groq2") is None
