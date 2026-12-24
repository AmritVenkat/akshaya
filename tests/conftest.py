import pytest


@pytest.fixture(autouse=True)
def amrit_home(tmp_path, monkeypatch):
    """Every test gets its own empty ~/.amrit."""
    monkeypatch.setenv("AMRIT_HOME", str(tmp_path / "home"))
    # no test daemon may look for, or listen on, the real Tailscale address
    monkeypatch.setattr("amrit.remote.tailscale_ip", lambda: None)
    # no test may press a real key, lock, sleep, blank or capture this machine
    monkeypatch.setattr("amrit.deck.Win32", NoMachine)
    # no test may open the microphone, load or download Whisper, or speak
    touched: list[str] = []
    for name in ("open_mic", "load_whisper", "make_speaker", "say_now", "list_voices", "_sapi"):
        monkeypatch.setattr(f"amrit.voice_service.{name}", _guard(name, touched))
    yield tmp_path / "home"
    # checked here too: the voice service turns errors into friendly messages
    assert not touched, f"test reached the real voice hardware/model: {touched}"


def _guard(name, touched):
    def guard(*args, **kwargs):
        touched.append(name)
        raise AssertionError(f"test reached the real voice layer: {name}")

    return guard


class NoMachine:
    def __getattr__(self, name):
        raise AssertionError(f"test reached the real machine layer: {name}")
