import asyncio
import os
import time
from pathlib import Path

import pytest

from akshaya import actions, organize
from akshaya.agent import Agent
from tests.test_phase5 import setup


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "user"
    (h / "Downloads").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: h))
    monkeypatch.setenv("USERPROFILE", str(h))
    return h


def _old(p: Path, data=b"x"):
    p.write_bytes(data)
    t = time.time() - 3600
    os.utime(p, (t, t))
    return p


def test_plan_sorts_by_type_and_skips_risky_files(home):
    d = home / "Downloads"
    for n in ("marks.pdf", "pic.PNG", "setup.exe", "data.csv", "weird.xyz", "client_secret_1.json"):
        _old(d / n)
    _old(d / "movie.mp4.crdownload")
    (d / "fresh.pdf").write_bytes(b"still downloading")              # changed just now
    (d / "Already").mkdir()
    p = organize.plan(organize.resolve("downloads"))
    to = {m["from"]: m["to"] for m in p["moves"]}
    assert to == {"marks.pdf": "PDFs/marks.pdf", "pic.PNG": "Images/pic.PNG",
                  "setup.exe": "Installers/setup.exe", "data.csv": "Spreadsheets/data.csv",
                  "weird.xyz": "Other/weird.xyz"}
    assert p["skipped"] == 3                                         # secret, partial, fresh
    assert "Move 5 files in Downloads" in organize.describe(p)


def test_resolve_refuses_unsafe_folders(home, akshaya_home):
    (home / ".ssh").mkdir()
    (home / "AppData" / "Local").mkdir(parents=True)
    for bad in (str(home), str(home / ".ssh"), str(home / "AppData" / "Local"),
                str(home.parent), "C:/Windows", str(akshaya_home), "nowhere-folder"):
        with pytest.raises(organize.OrganizeError):
            organize.resolve(bad)


def test_apply_moves_only_unchanged_files_and_undo_puts_back(home):
    d = home / "Downloads"
    _old(d / "a.pdf")
    _old(d / "b.png")
    _old(d / "c.txt")
    p = organize.plan(organize.resolve("downloads"))
    (d / "c.txt").write_bytes(b"changed after the preview")         # must be left alone
    (d / "PDFs").mkdir()
    _old(d / "PDFs" / "a.pdf", b"other")                             # name clash in target
    res = organize.apply(p)
    assert res["moved"] == 2 and res["skipped"] == ["c.txt"]
    assert (d / "PDFs" / "a (1).pdf").exists() and (d / "PDFs" / "a.pdf").read_bytes() == b"other"
    assert (d / "Images" / "b.png").exists() and (d / "c.txt").exists()
    back = organize.undo(str(organize.last_undo()))
    assert back["moved_back"] == 2
    assert (d / "a.pdf").exists() and (d / "b.png").exists()
    assert not (d / "Images").exists() and (d / "PDFs" / "a.pdf").exists()   # empty dir removed
    assert organize.last_undo() is None                              # each log undoes once


def test_undo_refuses_foreign_logs(home, tmp_path):
    bad = tmp_path / "evil.json"
    bad.write_text('{"folder": "x", "moves": []}')
    with pytest.raises(organize.OrganizeError):
        organize.undo(str(bad))


def test_chat_organize_makes_card_and_moves_only_after_yes(home):
    d = home / "Downloads"
    _old(d / "notes.pdf")
    _old(d / "photo.jpg")
    cfg, log, ks, router, mem, ap, hub, model = setup()
    agent = Agent(log, router, mem, hub=hub, approvals=ap)
    out = []

    async def send(m):
        out.append(m)

    asyncio.run(agent.chat([{"role": "user", "content": "please organize my Downloads"}], "you", send))
    text = out[-1]["text"]
    assert "Nothing has moved yet" in text and "notes.pdf" in text
    assert (d / "notes.pdf").exists()                               # preview only
    card = ap.list()[0]
    assert card["kind"] == "organize"
    status, result = asyncio.run(actions.execute(card, Path("."), _noop))
    assert status == "done" and "moved 2" in result
    assert (d / "PDFs" / "notes.pdf").exists() and (d / "Images" / "photo.jpg").exists()

    out.clear()
    asyncio.run(agent.chat([{"role": "user", "content": "undo the last organize"}], "you", send))
    card = ap.list()[0]
    assert card["kind"] == "undo_organize" and (d / "PDFs" / "notes.pdf").exists()
    status, _ = asyncio.run(actions.execute(card, Path("."), _noop))
    assert status == "done" and (d / "notes.pdf").exists()
    log.close()


async def _noop(*a, **k):
    return None


def test_find_names_matches_short_words_whole(tmp_path):
    from akshaya.events import EventLog
    from akshaya.files import FileIndex
    from akshaya import config

    log = EventLog(config.db_path(), config.logs_dir())
    idx = FileIndex(log._db, log._lock, [], "http://127.0.0.1:9", "none")
    with log._lock:
        for p in (r"C:\u\Documents\OS unit 3 notes.pdf", r"C:\u\Pictures\photos list.txt",
                  r"C:\u\Sem5\OS\scheduling.md", r"C:\u\dbms notes.txt"):
            log._db.execute("INSERT INTO files VALUES (?, 0, 1, 0, 1)", (p,))
    got = idx.find_names("find my OS notes", 5)
    assert got[0].endswith("OS unit 3 notes.pdf")
    assert any(g.endswith("scheduling.md") for g in got)
    assert not any("photos" in g or "dbms" in g for g in got)
    log.close()
