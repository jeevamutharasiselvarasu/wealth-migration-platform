from control_plane import env_file


def test_parse_handles_comments_quotes_and_equals_in_values():
    text = "# c\nA=1\nexport B=\"two\"\nC=DefaultEndpointsProtocol=https;AccountKey=k==\n\nbad line\n"
    assert env_file.parse_env_text(text) == {"A": "1", "B": "two", "C": "DefaultEndpointsProtocol=https;AccountKey=k=="}


def test_load_sets_missing_but_never_overrides(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("XT_NEW=from_file\nXT_KEEP=from_file\nXT_EMPTY=\n", encoding="utf-8")
    monkeypatch.delenv("XT_NEW", raising=False)
    monkeypatch.delenv("XT_EMPTY", raising=False)
    monkeypatch.setenv("XT_KEEP", "from_shell")
    applied = env_file.load_env_file(f)
    import os
    assert applied == ["XT_NEW"]
    assert os.environ["XT_NEW"] == "from_file" and os.environ["XT_KEEP"] == "from_shell"
    assert "XT_EMPTY" not in os.environ
    monkeypatch.delenv("XT_NEW")


def test_opt_out_and_missing_file(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("XT_OPT=1\n", encoding="utf-8")
    monkeypatch.delenv("XT_OPT", raising=False)
    monkeypatch.setenv("XODUS_LOAD_DOTENV", "0")
    assert env_file.load_env_file(f) == []
    monkeypatch.delenv("XODUS_LOAD_DOTENV")
    assert env_file.load_env_file(tmp_path / "nope.env") == []
