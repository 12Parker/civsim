"""M32: rule minds build houses from plans, piece by piece, near home."""
import json
from functools import lru_cache

from civsim.world.gen import generate
from civsim.world.world import World


@lru_cache(maxsize=1)
def _spec():
    return json.dumps(generate(seed=3, width=48, height=36, founders=4, bands=2, geo=True, peoples=True, society=True,
                               fire=True, build=True))


def test_plan_pieces_are_the_walls_a_door_a_roof_and_the_centre():
    from civsim.mind.backends.rule_bot import RuleBackend
    dirs = ["e", "w", "ne", "nw", "se", "sw"]
    hut = RuleBackend.plan_pieces("hut", dirs)
    assert [s for s, sh in hut if sh == "wall"] == [f"wall_{d}@0" for d in dirs[1:]]
    assert ("wall_e@0", "door") in hut and ("roof@0", "roof") in hut and ("centre@0", "hearth") in hut


def test_a_rule_bot_builds_a_hut_from_its_plan():
    import civsim.mind.backends.rule_bot as rb
    from civsim.sim.runner import build_minds
    w = World(json.loads(_spec()), seed=1)
    minds = build_minds(w, "rule")
    pid = sorted(w.living_ids())[0]
    p = w.people[pid]
    p.capacity = 500
    for k, n in {"wood": 40, "stone": 12, "reeds": 6}.items():
        p.add(k, n)
    m = minds[pid]
    rb.BUILDER = 1.0
    try:
        placed, at = 0, None
        for _ in range(160):
            p.energy = 10
            obs = w.observe(pid)
            m.perceive(obs)
            act = m.backend._builder(obs, m)
            if "building" in m.__dict__:
                at = tuple(m.__dict__["building"]["at"])
            if act is None:
                if at is not None:
                    break
                continue
            w.submit(pid, act)
            w.resolve_turn()
            placed += sum(1 for e in w.last_events[pid] if e["kind"] == "placed" and e["actor"] == pid)
    finally:
        rb.BUILDER = 0.01
    assert at is not None and placed >= 7, placed
    slots = {s for (q, s) in w.placed if q == at} | {s for (q, s) in w.placed if w.distance(q, at) == 1 and s.startswith("wall_")}
    assert "roof@0" in slots and "centre@0" in slots


def test_a_builder_gives_up_when_someone_builds_on_its_site():
    from civsim.sim.runner import build_minds
    w = World(json.loads(_spec()), seed=1)
    minds = build_minds(w, "rule")
    pid = sorted(w.living_ids())[0]
    m = minds[pid]
    obs = w.observe(pid)
    m.perceive(obs)
    site = next(p for p, t in m.seen.items() if t.get("walkable", True) and not t.get("building_id") and p != w.people[pid].pos)
    m.__dict__["building"] = {"plan": "hut", "at": site, "since": obs["turn"]}
    w.place_building("hut", site, sorted(w.living_ids())[1])
    obs = w.observe(pid)
    m.perceive(obs)
    assert m.backend._build_step(obs, m, m.__dict__["building"]) is None and "building" not in m.__dict__


def test_a_bridge_can_go_out_over_a_lake_segment_by_segment():
    from civsim.world import works
    w = World(json.loads(json.dumps(generate(seed=3, width=128, height=96, founders=3, bands=1, geo=True))), seed=1)
    lake = next((q for q in sorted(w.tiles) if w.terrain_at(q).name == "lake"
                 and any(w.in_bounds(w.grid.step(q, d)) and w.walkable(w.grid.step(q, d)) for d in w.grid.dirs)), None)
    if lake is None:
        import pytest
        pytest.skip("no lake on this map")
    d = next(d for d in w.grid.dirs if w.in_bounds(w.grid.step(lake, d)) and w.walkable(w.grid.step(lake, d)))
    shore = w.grid.step(lake, d)
    back = next(k for k in w.grid.dirs if w.grid.step(shore, k) == lake)
    pid = sorted(w.living_ids())[0]
    p = w.people[pid]
    p.pos = shore
    p.known_recipes.add("bridge")
    target, err = works.bridge_target(w, p, {"dir": back})
    assert err is None and target == lake
