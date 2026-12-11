"""Q2: sound. CC0 ambient loops served live, synthesised stand-ins and spot sounds in the viewer."""
from civsim.sim import sounds
from civsim.sim.replay import VIEWER_3D

PAGE = VIEWER_3D.read_text()


def test_the_loops_are_served_with_their_sources():
    served = sounds.served()
    assert set(served) == {f"/assets/sounds/{b}.mp3" for b in sounds.BEDS}
    assert all(ctype == "audio/mpeg" and len(body) > 50_000 for body, ctype in served.values())
    assert sum(len(b) for b, _ in served.values()) < 2_000_000
    src = (sounds.DIR / "SOURCES.md").read_text()
    assert "CC0" in src and all(f"{b}.mp3" in src for b in sounds.BEDS)


def test_the_viewer_mixes_beds_and_spot_sounds():
    for bed in ("wind", "rain", "birds", "night", "surf", "river", "cave", "fire"):
        assert f'soundBed("{bed}"' in PAGE
    for sfx in ("chop", "pick", "spade", "hammer", "horn", "bell", "chime"):
        assert f"  {sfx}: (o) =>" in PAGE
    assert "stronghold_claimed: \"horn\"" in PAGE and 'id="soundBtn"' in PAGE
    assert 'T("sound", () => soundTick(now))' in PAGE
    assert "if (!LIVE) throw" in PAGE              # replays don't fetch the files: they synthesise
