import os

from civsim.env import load_dotenv


def test_load_dotenv(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text('# comment\nexport A_KEY="abc"\nB_KEY=xyz\nPRESET=fromfile\n\nnot a line\n')
    monkeypatch.delenv("A_KEY", raising=False)
    monkeypatch.delenv("B_KEY", raising=False)
    monkeypatch.setenv("PRESET", "fromshell")
    assert sorted(load_dotenv(f)) == ["A_KEY", "B_KEY"]
    assert os.environ["A_KEY"] == "abc" and os.environ["B_KEY"] == "xyz"
    assert os.environ["PRESET"] == "fromshell"     # shell wins
