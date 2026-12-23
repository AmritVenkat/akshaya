import pytest


@pytest.fixture(autouse=True)
def amrit_home(tmp_path, monkeypatch):
    """Every test gets its own empty ~/.amrit."""
    monkeypatch.setenv("AMRIT_HOME", str(tmp_path / "home"))
    return tmp_path / "home"
