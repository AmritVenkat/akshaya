from akshaya.redact import redact, redact_obj


def test_known_key_formats_are_removed():
    secrets = [
        "gsk_" + "a" * 40,
        "AIza" + "B" * 35,
        "ghp_" + "c" * 36,
        "github_pat_" + "d" * 50,
        "tvly-" + "e" * 24,
        "sk-" + "f" * 40,
        "ya29." + "g" * 30,
    ]
    for s in secrets:
        out = redact(f"using {s} now")
        assert s not in out
        assert "REDACTED" in out


def test_assignments_and_bearer():
    assert "hunter2" not in redact("password=hunter2")
    assert "hunter2" not in redact('api_key: "hunter2"')
    assert "abcdefghij" not in redact("Authorization: Bearer abcdefghij")


def test_normal_text_untouched():
    text = "groq/llama  task=classify  tokens=1.2k  0.8s"
    assert redact(text) == text


def test_sensitive_dict_keys():
    out = redact_obj({"token": "xyz", "nested": [{"password": "p"}], "model": "llama"})
    assert out == {"token": "[REDACTED]", "nested": [{"password": "[REDACTED]"}], "model": "llama"}
