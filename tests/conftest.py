import pytest


@pytest.fixture(autouse=True)
def amrit_home(tmp_path, monkeypatch):
    """Every test gets its own empty ~/.amrit."""
    monkeypatch.setenv("AMRIT_HOME", str(tmp_path / "home"))
    # no test daemon may look for, or listen on, the real Tailscale address
    monkeypatch.setattr("amrit.remote.tailscale_ip", lambda: None)
    return tmp_path / "home"
