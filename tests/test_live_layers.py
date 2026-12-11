"""Live worlds show what logs show: the same compact state (roads, sites, art, designs...) and the gallery flag."""
import json

from civsim.sim.live import LiveSim
from civsim.sim.log import compact_state
from civsim.sim.runner import LLMOptions, build_minds
from civsim.world.gen import generate
from civsim.world.world import World
from tests.conftest import HEX

LAYERS = ("weather", "place_names", "roads", "settlements", "sites", "artworks", "landwork", "designs")


def test_live_frames_carry_every_world_layer_the_snapshot_has(tmp_path):
    spec = json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, geo=True, create=True, hunger=False)))
    w = World(spec, seed=1)
    w.__dict__.setdefault("designs", {})["d:1"] = {"id": "d:1", "name": "test", "form": "tool", "by": sorted(w.people)[0],
                                                   "traits": {}, "turn": 0, "version": 1}
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    q = sim.subscribe()
    for _ in range(3):
        sim.step_once()
    frames = [json.loads(m)["frame"] for m in q.queue]
    snap = w.snapshot()
    present = [k for k in LAYERS if snap.get(k)]           # empty layers are left out of frames
    assert "designs" in present
    for k in present:
        assert any(k in f for f in frames), k                 # before the fix, live frames had none of these
    assert "d:1" in frames[0]["designs"]
    assert "designs" not in frames[-1]                        # R1: sent again only when it changes
    init = sim.init_payload()
    assert init["meta"]["create"] is True
    assert "d:1" in init["frames"][0]["designs"]              # the buffer starts complete                     # the viewer shows the Gallery button from the start
    sim.stop()


def test_compact_state_sends_only_changed_tiles():
    w = World.from_file(HEX, seed=2)
    last = {}
    first = compact_state(w.snapshot(), last)
    again = compact_state(w.snapshot(), last)
    assert first["tiles"] and again["tiles"] == {}


def test_old_worlds_have_no_gallery_flag(tmp_path):
    w = World.from_file(HEX, seed=2)
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    assert "create" not in sim.init_payload()["meta"]
    sim.stop()


def test_viewer_keys_always_answer():
    from pathlib import Path
    page = (Path(__file__).resolve().parents[1] / "viewer" / "world3d.html").read_text()
    assert 'notice("No caves in this world")' in page and "Caves shown:" in page
    assert "if (e.shiftKey) goToCave(); else toggleCaves();" in page          # shift+C flies to the nearest mouth
    assert "R.meta.create ||" in page and "No gallery here" in page


def test_unchanged_layers_and_minds_are_sent_once_and_survive_trimming(tmp_path):
    spec = json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, geo=True, create=True, hunger=False)))
    w = World(spec, seed=1)
    w.__dict__.setdefault("designs", {})["d:1"] = {"id": "d:1", "name": "test", "form": "tool", "by": sorted(w.people)[0],
                                                   "traits": {}, "turn": 0, "version": 1}
    sim = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0, buffer=5)
    for _ in range(12):
        sim.step_once()
    init = sim.init_payload()
    assert len(init["frames"]) == 5 and "d:1" in init["frames"][0]["designs"]
    assert set(init["frames"][0]["minds"]) == set(init["frames"][0]["people"])
    sim.stop()
