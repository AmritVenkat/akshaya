import asyncio

import pytest

from amrit import config
from amrit import profile as prof
from amrit.vault import Locked, Vault, VaultError, runnable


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


TEST_CODE = "test-only-pass-7"     # a made-up passcode used only by these tests


def _vault(tmp_path, **kw):
    v = Vault(tmp_path / "vault", kdf_n=2 ** 10, **kw)
    v.setup(TEST_CODE)
    return v


def test_vault_encrypts_files_and_list(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    secret = b"%PDF marks: 97/100 " * 50
    (src / "12th marksheet.pdf").write_bytes(secret)
    v = _vault(tmp_path)
    added = v.add([str(src / "12th marksheet.pdf")], "Marksheets")
    v.add([str(src / "12th marksheet.pdf")], "Marksheets")
    lst = v.list()
    assert len(lst["items"]) == 2 and "Marksheets" in lst["categories"]
    # nothing readable on disk: not the content, not the file name, not the passcode
    for f in (tmp_path / "vault").rglob("*"):
        if f.is_file():
            raw = f.read_bytes()
            assert b"marks: 97" not in raw and b"marksheet" not in raw and TEST_CODE.encode() not in raw
    opened = v.open(added[0]["id"])
    assert opened.read_bytes() == secret and opened.name == "12th marksheet.pdf"
    assert opened.is_relative_to((tmp_path / "vault" / ".open").resolve())
    i = v.update(added[0]["id"], {"category": "Certificates", "starred": True, "tags": ["school"]})
    assert i["category"] == "Certificates" and v.list()["items"][0]["id"] == i["id"]   # starred first
    v.remove(i["id"])
    assert any((tmp_path / "vault" / ".trash").iterdir())                            # recoverable
    with pytest.raises(VaultError):
        v.open(i["id"])


def test_vault_lock_unlock_and_wrong_passcode(tmp_path):
    (tmp_path / "a.txt").write_text("hello")
    v = _vault(tmp_path)
    item = v.add([str(tmp_path / "a.txt")], "Other")[0]
    v.open(item["id"])
    v.lock()
    assert not (tmp_path / "vault" / ".open").exists()           # decrypted copies wiped
    with pytest.raises(Locked):
        v.list()
    with pytest.raises(VaultError, match="Wrong passcode"):
        v.unlock("not-it")
    # a fresh object (daemon restart) starts locked and opens with the right code
    v2 = Vault(tmp_path / "vault", kdf_n=2 ** 10)
    assert v2.status() == {**v2.status(), "set_up": True, "unlocked": False}
    v2.unlock(TEST_CODE)
    assert v2.open(item["id"]).read_text() == "hello"
    # the passcode is not stored anywhere in the vault folder
    assert TEST_CODE not in (tmp_path / "vault" / "lock.json").read_text()


def test_vault_backs_off_after_wrong_tries(tmp_path):
    v = _vault(tmp_path)
    v.lock()
    for _ in range(5):
        with pytest.raises(VaultError):
            v.unlock("nope")
    assert v.status()["wait"] > 0
    with pytest.raises(VaultError, match="Wait"):
        v.unlock(TEST_CODE)


def test_vault_auto_locks(tmp_path):
    v = _vault(tmp_path)
    v.auto_lock = 0                     # set after setup, so setup itself is not cut short
    import time as _t
    _t.sleep(0.01)
    v.tick()
    assert not v.status()["unlocked"]


def test_vault_detects_tampering(tmp_path):
    (tmp_path / "a.bin").write_bytes(b"x" * 3000)
    v = _vault(tmp_path)
    item = v.add([str(tmp_path / "a.bin")], "Other")[0]
    blob = tmp_path / "vault" / "data" / f"{item['id']}.bin"
    raw = bytearray(blob.read_bytes())
    raw[-5] ^= 1
    blob.write_bytes(bytes(raw))
    with pytest.raises(VaultError, match="damaged"):
        v.open(item["id"])
    blob.write_bytes(bytes(raw[:-40]))                            # cut short
    with pytest.raises(VaultError):
        v.open(item["id"])


def test_vault_multi_chunk_roundtrip(tmp_path, monkeypatch):
    import amrit.vault as vm
    monkeypatch.setattr(vm, "CHUNK", 1000)
    data = bytes(range(256)) * 20                                 # 5120 bytes, 6 chunks
    (tmp_path / "big.bin").write_bytes(data)
    v = _vault(tmp_path)
    item = v.add([str(tmp_path / "big.bin")], "Other")[0]
    assert v.open(item["id"]).read_bytes() == data
    (tmp_path / "empty.txt").write_bytes(b"")
    e = v.add([str(tmp_path / "empty.txt")], "Other")[0]
    assert v.open(e["id"]).read_bytes() == b""


def test_vault_setup_rules_and_change(tmp_path):
    v = Vault(tmp_path / "vault", kdf_n=2 ** 10)
    with pytest.raises(VaultError):
        v.setup("abc")                                            # too short
    v.setup(TEST_CODE)
    with pytest.raises(VaultError):
        v.setup(TEST_CODE)                                        # only once
    v.change_passcode(TEST_CODE, "another-test-9")
    v.lock()
    with pytest.raises(VaultError):
        v.unlock(TEST_CODE)
    v.unlock("another-test-9")


def test_vault_moves_old_plain_files_in(tmp_path):
    import json
    base = tmp_path / "vault"
    (base / "Resume").mkdir(parents=True)
    (base / "Resume" / "cv.pdf").write_bytes(b"old plain cv")
    (base / "index.json").write_text(json.dumps([{"id": "x", "name": "cv.pdf", "file": "Resume/cv.pdf",
                                                   "category": "Resume", "tags": ["job"], "starred": True}]))
    v = Vault(base, kdf_n=2 ** 10)
    assert v.status()["plain_files"]
    assert v.setup(TEST_CODE)["moved"] == 1
    assert not (base / "index.json").exists() and not (base / "Resume").exists()
    item = v.list()["items"][0]
    assert item["tags"] == ["job"] and v.open(item["id"]).read_bytes() == b"old plain cv"


def test_vault_rejects_bad_input(tmp_path):
    v = _vault(tmp_path)
    with pytest.raises(VaultError):
        v.add([str(tmp_path / "missing.pdf")], "Other")
    assert v.add([], "../../etc") == []
    (tmp_path / "a.txt").write_text("x")
    item = v.add([str(tmp_path / "a.txt")], "../../evil")[0]
    assert ".." not in item["category"]
    with pytest.raises(VaultError):
        v.open("../../index")


def test_runnable_files_are_flagged(tmp_path):
    assert runnable(tmp_path / "setup.EXE") and not runnable(tmp_path / "marks.pdf")


def test_daemon_vault_methods(tmp_path):
    from tests.test_phase6 import _daemon

    d = _daemon()
    d.vault = Vault(tmp_path / "vault", kdf_n=2 ** 10)
    f = tmp_path / "resume.pdf"
    f.write_bytes(b"x")
    out = []

    async def send(m):
        out.append(m)

    asyncio.run(d._m_vault_add({"paths": [str(f)], "category": "Resume"}, send, None))
    assert out[-1]["type"] == "error" and "locked" in out[-1]["message"]
    asyncio.run(d._m_vault_setup({"passcode": TEST_CODE}, send, None))
    assert out[-1]["type"] == "vault_status" and out[-1]["unlocked"]
    asyncio.run(d._m_vault_add({"paths": [str(f)], "category": "Resume"}, send, None))
    assert out[-1]["type"] == "vault_added"
    asyncio.run(d._m_vault_list({}, send, None))
    assert out[-1]["items"][0]["name"] == "resume.pdf"
    asyncio.run(d._m_vault_open({"id": "nope"}, send, None))
    assert out[-1]["type"] == "error"
    asyncio.run(d._m_vault_lock({}, send, None))
    asyncio.run(d._m_vault_unlock({"passcode": "wrong-one"}, send, None))
    assert out[-1]["type"] == "error"
    asyncio.run(d._m_vault_unlock({"passcode": TEST_CODE}, send, None))
    assert out[-1]["unlocked"]
    # the passcode never reaches the event log
    assert all(TEST_CODE not in str(e) for e in d.log.query(limit=200))


def test_rename_migrates_keys_and_google_from_old_names(monkeypatch, tmp_path):
    from amrit import keys
    from amrit.connectors import google as gg
    from tests.fakes import DictBackend as FakeKeyring

    kr = FakeKeyring()
    kr.set_password(keys.LEGACY_SERVICES[-1], "groq:main", "secret-1")
    ks = keys.KeyStore(tmp_path / "k.db", backend=kr)
    assert ks.secret("groq", "main") == "secret-1"
    assert kr.get_password(keys.SERVICE, "groq:main") == "secret-1"   # copied across
    ks.remove("groq", "main")
    assert kr.get_password(keys.LEGACY_SERVICES[-1], "groq:main") is None

    kr.set_password(gg.LEGACY_SERVICES[-1], gg.KEYRING_USER, "{}")
    monkeypatch.setattr(gg, "_keyring", lambda: kr)
    assert gg.is_connected() and kr.get_password(gg.SERVICE, gg.KEYRING_USER) == "{}"


def test_home_moves_old_data_folder(monkeypatch, tmp_path):
    monkeypatch.delenv("AMRIT_HOME", raising=False)
    monkeypatch.delenv("BUDDY_HOME", raising=False)
    monkeypatch.setattr(config.Path, "home", lambda: tmp_path)
    (tmp_path / ".buddy").mkdir()
    (tmp_path / ".buddy" / "config.toml").write_text("x")
    assert config.home() == tmp_path / ".amrit"
    assert (tmp_path / ".amrit" / "config.toml").exists() and not (tmp_path / ".buddy").exists()


def test_db_path_adopts_old_database():
    old = config.home() / "buddy.sqlite3"
    config.home().mkdir(parents=True, exist_ok=True)
    old.write_bytes(b"x")
    assert config.db_path().name == "amrit.sqlite3" and config.db_path().exists()
    assert not old.exists()


def test_bot_name_is_fixed_to_amrit():
    from amrit import profile
    from amrit.naming import CREDIT, bot_name

    assert bot_name() == "Amrit" and CREDIT == "Built by Amrit"
    profile.save({**profile.empty(), "bot_name": "Spidey"})   # an old profile field is ignored
    assert bot_name() == "Amrit" and "bot_name" not in profile.load()
    from amrit.agent import SYSTEM_PROMPT

    assert SYSTEM_PROMPT.format(bot=bot_name(), today="x").startswith("You are Amrit,")


def test_old_names_are_migrated(tmp_path, monkeypatch):
    from amrit import config, keys
    from amrit.connectors import google as gg

    monkeypatch.delenv("AMRIT_HOME", raising=False)
    monkeypatch.delenv("AKSHAYA_HOME", raising=False)
    monkeypatch.delenv("BUDDY_HOME", raising=False)
    monkeypatch.setattr(config.Path, "home", classmethod(lambda cls: tmp_path))
    old = tmp_path / ".akshaya"
    old.mkdir()
    (old / "akshaya.sqlite3").write_bytes(b"")
    assert config.home() == tmp_path / ".amrit" and not old.exists()
    assert config.db_path().name == "amrit.sqlite3" and config.db_path().exists()

    store = {("akshaya-agent", "groq:main"): "made-up-key", ("akshaya-agent", "google:oauth"): "{}"}

    class KR:
        def get_password(self, s, u): return store.get((s, u))
        def set_password(self, s, u, v): store[(s, u)] = v
        def delete_password(self, s, u): store.pop((s, u), None)

    ks = keys.KeyStore(config.db_path(), KR())
    assert ks.secret("groq", "main") == "made-up-key"
    assert store[(keys.SERVICE, "groq:main")] == "made-up-key"
    monkeypatch.setattr(gg, "_keyring", lambda: KR())
    assert gg.read_secret("google:oauth") == "{}" and store[(gg.SERVICE, "google:oauth")] == "{}"

