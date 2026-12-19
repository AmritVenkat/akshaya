import pytest


@pytest.fixture(autouse=True)
def akshaya_home(tmp_path, monkeypatch):
    """Every test gets its own empty ~/.akshaya."""
    monkeypatch.setenv("AKSHAYA_HOME", str(tmp_path / "home"))
    return tmp_path / "home"
