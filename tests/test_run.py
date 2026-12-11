import json

from civsim.body.person import INVENTORY_CAP, MAX_ENERGY
from civsim.sim.log import TurnLogger
from civsim.sim.runner import build_minds, run, step
from civsim.world.world import World
from tests.conftest import PROTO


def _run(seed, turns=200, backend="random"):
    world = World.from_file(PROTO, seed=seed)
    return run(world, build_minds(world, backend), turns)


def check_invariants(world: World):
    for p in world.people.values():
        assert world.walkable(p.pos)
        assert 0 <= p.energy <= MAX_ENERGY
        assert p.total_items() <= INVENTORY_CAP
        assert all(v > 0 for v in p.inventory.values())
    for t in world.tiles.values():
        assert all(v >= 0 for v in t.resources.values())
        if t.building_id:
            assert world.buildings[t.building_id].pos == t.pos


def test_random_bots_run_200_turns_with_invariants():
    world = World.from_file(PROTO, seed=1)
    minds = build_minds(world, "random")
    for _ in range(200):
        step(world, minds)
        check_invariants(world)
    assert world.turn == 200
    total_ok = sum(v["ok"] for st in world.stats.values() for v in st.values())
    total_bad = sum(v["rejected"] for st in world.stats.values() for v in st.values())
    assert total_ok > 0 and total_bad > 0   # validators are being exercised both ways


def test_same_seed_is_reproducible():
    assert _run(7).state_hash() == _run(7).state_hash()


def test_different_seed_differs():
    assert _run(7).state_hash() != _run(8).state_hash()


def test_many_seeds_never_crash():
    for seed in range(20):
        check_invariants(_run(seed, turns=150))


def test_broken_mind_does_not_crash_world():
    world = World.from_file(PROTO)
    minds = build_minds(world)

    class Broken:
        def decide(self, obs, mind):
            raise RuntimeError("boom")

    minds["ada"].backend = Broken()
    events = step(world, minds)
    assert world.turn == 1
    assert not any(e["actor"] == "ada" and e["kind"] == "action_rejected" for e in events)


def test_log_is_valid_jsonl(tmp_path):
    world = World.from_file(PROTO, seed=3)
    minds = build_minds(world, "rule")
    path = tmp_path / "run.jsonl"
    with TurnLogger(path) as log:
        log.header(world, {pid: "random" for pid in minds})
        run(world, minds, 10, log)
        log.footer(world)
    lines = [json.loads(l) for l in path.read_text().splitlines()]
    assert [l["type"] for l in lines] == ["header"] + ["turn"] * 10 + ["footer"]
    assert lines[-1]["state_hash"] == world.state_hash()
    assert set(lines[1]["observations"]) == {"ada", "bram", "cleo"}
    assert set(lines[1]["minds"]["ada"]["drives"]) == {"hunger", "rest", "safety", "curiosity", "social", "ambition", "kin"}


def test_observation_shape(world=None):
    world = World.from_file(PROTO)
    obs = world.observe("ada")
    assert set(obs) >= {"turn", "self", "visible_tiles", "people_nearby", "offers_to_me",
                        "last_events", "catalog"}
    assert len(obs["visible_tiles"]) == 20         # 5x5 window clipped at the top edge (y=-1)
    assert set(obs["catalog"]["recipes"]) == {"hut", "stone_axe"}   # only what Ada knows
    json.dumps(obs)                                 # must be serialisable for an LLM
