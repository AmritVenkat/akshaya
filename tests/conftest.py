import pytest


@pytest.fixture(autouse=True)
def amrit_home(tmp_path, monkeypatch):
    """Every test gets its own empty ~/.amrit."""
    monkeypatch.setenv("AMRIT_HOME", str(tmp_path / "home"))
    # no test daemon may look for, or listen on, the real Tailscale address
    monkeypatch.setattr("amrit.remote.tailscale_ip", lambda: None)
    # no test may press a real key, lock, sleep, blank or capture this machine
    monkeypatch.setattr("amrit.deck.Win32", NoMachine)
    return tmp_path / "home"


class NoMachine:
    def __getattr__(self, name):
        raise AssertionError(f"test reached the real machine layer: {name}")
