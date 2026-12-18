import pytest


@pytest.fixture(autouse=True)
def buddy_home(tmp_path, monkeypatch):
    """Every test gets its own empty ~/.buddy."""
    monkeypatch.setenv("BUDDY_HOME", str(tmp_path / "home"))
    return tmp_path / "home"
