import asyncio

import pytest

from akshaya import config
from akshaya import profile as prof
from akshaya.vault import Vault, VaultError, runnable


def test_profile_clean_keeps_known_fields_and_safe_links():
    p = prof.clean({
        "name": "Amrit", "evil": "x",
        "skills": [{"name": "Python", "level": 9}, {"name": ""}, "junk"],
        "links": [{"label": "GitHub", "url": "https://github.com/x"},
                  {"label": "bad", "url": "javascript:alert(1)"}],
    })
    assert "evil" not in p and p["name"] == "Amrit"
    assert p["skills"] == [{"name": "Python", "level": 5, "group": ""}]
    assert p["links"][1]["url"] == ""


def test_profile_save_load_roundtrip():
    prof.save({"headline": "CS student", "certificates": [{"title": "AWS CCP", "issuer": "AWS"}]})
    p = prof.load()
    assert p["headline"] == "CS student" and p["certificates"][0]["issuer"] == "AWS"


def test_auto_stack_counts_repos():
    stack = prof.auto_stack([{"stack": ["Python", "Qt"]}, {"stack": ["Python"]}])
    assert stack[0] == {"name": "Python", "repos": 2}


def test_vault_add_list_update_remove(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "12th marksheet.pdf").write_bytes(b"%PDF fake")
    v = Vault(tmp_path / "vault")
    added = v.add([str(src / "12th marksheet.pdf")], "Marksheets")
    again = v.add([str(src / "12th marksheet.pdf")], "Marksheets")
    assert again[0]["name"] == "12th marksheet (1).pdf"          # no overwrite
    lst = v.list()
    assert len(lst["items"]) == 2 and "Marksheets" in lst["categories"]
    i = v.update(added[0]["id"], {"category": "Certificates", "starred": True, "tags": ["school"]})
    assert i["category"] == "Certificates" and v.path(i["id"]).parent.name == "Certificates"
    assert v.list()["items"][0]["id"] == i["id"]                  # starred first
    v.remove(i["id"])
    assert (tmp_path / "vault" / ".trash").iterdir()              # recoverable
    with pytest.raises(VaultError):
        v.path(i["id"])


def test_vault_rejects_bad_input(tmp_path):
    v = Vault(tmp_path / "vault")
    with pytest.raises(VaultError):
        v.add([str(tmp_path / "missing.pdf")], "Other")
    assert v.add([], "../../etc") == []
    (tmp_path / "a.txt").write_text("x")
    item = v.add([str(tmp_path / "a.txt")], "../../evil")[0]
    assert ".." not in item["file"] and v.path(item["id"]).is_relative_to((tmp_path / "vault").resolve())


def test_runnable_files_are_flagged(tmp_path):
    assert runnable(tmp_path / "setup.EXE") and not runnable(tmp_path / "marks.pdf")


def test_daemon_vault_methods(tmp_path):
    from tests.test_phase6 import _daemon

    d = _daemon()
    f = tmp_path / "resume.pdf"
    f.write_bytes(b"x")
    out = []

    async def send(m):
        out.append(m)

    asyncio.run(d._m_vault_add({"paths": [str(f)], "category": "Resume"}, send, None))
    assert out[-1]["type"] == "vault_added"
    asyncio.run(d._m_vault_list({}, send, None))
    assert out[-1]["items"][0]["name"] == "resume.pdf"
    asyncio.run(d._m_vault_path({"id": "nope"}, send, None))
    assert out[-1]["type"] == "error"


def test_rename_migrates_keys_and_google_from_old_names(monkeypatch, tmp_path):
    from akshaya import keys
    from akshaya.connectors import google as gg
    from tests.fakes import DictBackend as FakeKeyring

    kr = FakeKeyring()
    kr.set_password(keys.LEGACY_SERVICE, "groq:main", "secret-1")
    ks = keys.KeyStore(tmp_path / "k.db", backend=kr)
    assert ks.secret("groq", "main") == "secret-1"
    assert kr.get_password(keys.SERVICE, "groq:main") == "secret-1"   # copied across
    ks.remove("groq", "main")
    assert kr.get_password(keys.LEGACY_SERVICE, "groq:main") is None

    kr.set_password(gg.LEGACY_SERVICE, gg.KEYRING_USER, "{}")
    monkeypatch.setattr(gg, "_keyring", lambda: kr)
    assert gg.is_connected() and kr.get_password(gg.SERVICE, gg.KEYRING_USER) == "{}"


def test_home_moves_old_data_folder(monkeypatch, tmp_path):
    monkeypatch.delenv("AKSHAYA_HOME", raising=False)
    monkeypatch.delenv("BUDDY_HOME", raising=False)
    monkeypatch.setattr(config.Path, "home", lambda: tmp_path)
    (tmp_path / ".buddy").mkdir()
    (tmp_path / ".buddy" / "config.toml").write_text("x")
    assert config.home() == tmp_path / ".akshaya"
    assert (tmp_path / ".akshaya" / "config.toml").exists() and not (tmp_path / ".buddy").exists()


def test_db_path_adopts_old_database():
    old = config.home() / "buddy.sqlite3"
    config.home().mkdir(parents=True, exist_ok=True)
    old.write_bytes(b"x")
    assert config.db_path().name == "akshaya.sqlite3" and config.db_path().exists()
    assert not old.exists()
