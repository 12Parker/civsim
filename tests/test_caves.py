"""T7 of docs/terrain-plan.md: caves, a world below."""
import json

import pytest

from civsim.protocol.actions import Action
from civsim.world import caves
from civsim.world.gen import generate
from civsim.world.world import World


@pytest.fixture(scope="module")
def spec():
    return json.loads(json.dumps(generate(seed=3, width=160, height=120, founders=4, bands=2, geo=True, fire=True)))


def fresh(spec):
    w = World(json.loads(json.dumps(spec)), seed=1)
    p = w.people[sorted(w.people)[0]]
    p.pos = tuple(spec["caves"]["entrances"][0])
    return w, p


def turn(w, actions=None):
    for pid in w.living_ids():
        w.submit(pid, (actions or {}).get(pid, Action("wait")))
    return w.resolve_turn()


def test_caves_are_sparse_wind_under_the_land_and_hold_what_the_surface_doesnt(spec):
    c = spec["caves"]
    assert 2 <= len(c["systems"]) <= 6 and len(c["cells"]) > 50
    kinds = {k for v in c["cells"].values() for k in v}
    assert {"stone", "tin", "ochre"} <= kinds
    assert any(lm["kind"] == "cave mouth" for lm in spec["landmarks"])
    assert "caves" not in generate(seed=7)


def test_going_down_moving_in_the_dark_and_coming_up(spec):
    w, p = fresh(spec)
    assert w.validate(p, Action("ascend"))
    turn(w, {p.id: Action("descend")})
    assert caves.underground(p) and w.people[p.id].to_dict()["depth"] == 1
    obs = w.observe(p.id)
    assert obs["self"]["underground"] and all(t["terrain"] == "cave" for t in obs["visible_tiles"])
    assert "animals_nearby" not in obs or obs["animals_nearby"] == []
    dark = len(obs["visible_tiles"])
    p.add("torch", 1)
    assert len(w.observe(p.id)["visible_tiles"]) >= dark
    rock = next(d for d in w.grid.dirs if tuple(w.grid.step(p.pos, d)) not in caves.cells(w))
    assert w.validate(p, Action("move", {"dir": rock})) == "solid rock that way"
    turn(w, {p.id: Action("ascend")})
    assert not caves.underground(p)


def test_a_cave_is_out_of_the_cold_and_holds_minerals(spec):
    from civsim.world.rooms import sheltered
    w, p = fresh(spec)
    turn(w, {p.id: Action("descend")})
    assert sheltered(w, p) == "cave"
    cell = next(pos for pos, c in sorted(caves.cells(w).items()) if c.resources.get("tin"))
    p.pos = cell
    p.inventory.clear()
    turn(w, {p.id: Action("gather", {"resource": "tin"})})
    assert p.count("tin") >= 1


def test_paintings_stay_for_others_to_find(spec):
    w, p = fresh(spec)
    q = w.people[sorted(w.people)[1]]
    q.pos = p.pos
    turn(w, {p.id: Action("descend"), q.id: Action("descend")})
    assert w.validate(p, Action("paint", {"message": "We were here"}))           # no ochre yet
    p.add("ochre", 1)
    events = turn(w, {p.id: Action("paint", {"message": "We were here"})})
    assert w.snapshot()["paintings"][0]["message"] == "We were here"
    assert any(e["kind"] == "saw_painting" and e["actor"] == q.id for e in events)


def test_rule_minds_use_caves_and_are_never_trapped(spec):
    from civsim.world import world as W
    from civsim.sim.runner import build_minds, run
    w = World(json.loads(json.dumps(generate(seed=3, width=160, height=120, founders=8, bands=2, geo=True, fire=True))), seed=1)
    seen = {"descended": 0, "died_below": 0}
    orig = W.World.emit

    def emit(self, k, a=None, d=None, i=None):
        if k == "descended":
            seen["descended"] += 1
        if k == "died" and self.people[a].__dict__.get("depth"):
            seen["died_below"] += 1
        return orig(self, k, a, d, i)
    W.World.emit = emit
    try:
        run(w, build_minds(w, "rule"), 900)
    finally:
        W.World.emit = orig
    assert seen["descended"] > 0 and seen["died_below"] == 0
