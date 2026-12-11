"""B3: building in walk view: would it go on that tile (check_at), and build it there, walking there first."""
import pytest

from civsim.sim.live import LiveSim
from civsim.sim.runner import LLMOptions, build_minds
from civsim.world.world import World
from tests.conftest import PROTO


@pytest.fixture
def sim(tmp_path):
    w = World.from_file(PROTO, seed=1)
    s = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    s.step_once()
    me = w.people["ada"]
    me.known_recipes.add("hut")
    me.capacity = 200
    for k, n in w.recipes["hut"].cost.items():
        me.add(k, n)
    s.control({"play": {"as": "ada"}})
    yield s
    s.stop(save=False)


def spot(w, me, far: bool):
    for t in sorted(w.tiles):
        if w.walkable(t) and w.tiles[t].building_id is None and w.terrain_at(t).name == "grass":
            d = w.distance(t, me.pos)
            if (far and 3 <= d <= 6) or (not far and d == 0):
                return t
    return None


def test_check_at_says_whether_it_would_go_there(sim):
    w, me = sim.world, sim.world.people["ada"]
    t = spot(w, me, far=True)
    assert t is not None
    ok = sim.control({"play": {"check_at": {"type": "hut", "pos": list(t)}}})["play_result"]
    assert ok == {"ok": True, "error": None}
    water = next(p for p in sorted(w.tiles) if not w.walkable(p))
    bad = sim.control({"play": {"check_at": {"type": "hut", "pos": list(water)}}})["play_result"]
    assert bad["ok"] is False and bad["error"]
    with pytest.raises(ValueError):
        sim.control({"play": {"build_at": {"type": "hut", "pos": list(water)}}})


def test_build_at_a_far_tile_walks_there_then_builds(sim):
    w, me = sim.world, sim.world.people["ada"]
    t = spot(w, me, far=True)
    out = sim.control({"play": {"build_at": {"type": "hut", "pos": list(t)}}})["play_result"]
    assert out["doing"] == "walking" and out["to"] == list(t)
    for _ in range(40):
        sim.step_once()
        if any(b.type == "hut" and b.pos == t for b in w.buildings.values()):
            break
        me.energy = 10
    assert any(b.type == "hut" and b.pos == t and b.owner_id == "ada" for b in w.buildings.values())
    assert sim.minds["ada"].backend.__dict__.get("goal") is None


def test_the_viewer_has_a_walk_view_hotbar():
    from civsim.sim.replay import VIEWER_3D
    page = VIEWER_3D.read_text()
    assert 'id="hotbar"' in page and "function walkBuildTick" in page and "play: { check_at: cmd }" in page
    assert "play: { build_at: cmd }" in page
