"""K4 of docs/creation-plan.md: monuments and castles, founded by one, built by many."""
import json

import pytest

from civsim.protocol.actions import Action
from civsim.world import monuments as M
from civsim.world.gen import generate
from civsim.world.world import World


@pytest.fixture
def world():
    spec = json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, create=True, hunger=False)))
    return World(spec, seed=1)


def act(w, actions):
    for q in w.living_ids():
        w.submit(q, actions.get(q, Action("wait")))
    return w.resolve_turn()


def spot(w, bp):
    p = w.people[sorted(w.people)[0]]
    for pos in sorted(w.tile_order):
        p.pos = pos
        if w.validate(p, Action("found", {"blueprint": bp, "material": "stone"})) is None:
            return p
    raise AssertionError("no room")


def test_a_statue_is_founded_built_together_and_stands(world):
    p = spot(world, "statue")
    act(world, {p.id: Action("found", {"blueprint": "statue", "material": "stone", "dedication": "Ada",
                                       "inscription": "She taught us fire"})})
    site = world.sites["site1"]
    assert M.needs(site) == {"labour": 8, "stone": 8}
    helper = world.people[sorted(world.people)[1]]
    helper.pos = p.pos
    p.add("stone", 8)
    events = []
    for _ in range(8):
        events += act(world, {p.id: Action("contribute", {"site": "site1", "items": {"stone": 8} if p.count("stone") else {}}),
                              helper.id: Action("contribute", {"site": "site1"})})
        if site["done"]:
            break
    assert site["done"] and set(site["workers"]) == {p.id, helper.id}
    fin = next(e for e in events if e["kind"] == "monument_finished")
    assert fin["data"]["inscription"] == "She taught us fire"
    assert any(lm["kind"] == "statue" and lm["inscription"] == "She taught us fire" for lm in world.spec["landmarks"])
    assert any(b.type == "statue" for b in world.buildings.values())


def test_bands_build_one_at_a_time_and_big_ones_need_a_settlement(world):
    p = spot(world, "statue")
    assert "settlement of 8" in world.validate(p, Action("found", {"blueprint": "castle"}))
    act(world, {p.id: Action("found", {"blueprint": "statue", "material": "stone"})})
    assert "already has a site" in world.validate(p, Action("found", {"blueprint": "stone_circle"}))
    far = world.people[sorted(world.people)[1]]
    far.pos = (0, 0) if world.in_bounds((0, 0)) else far.pos
    assert world.validate(far, Action("contribute", {"site": "site1"})) == "go to the site first"


def test_rule_minds_raise_monuments_in_a_creative_world():
    from civsim.sim.runner import build_minds, run
    spec = json.loads(json.dumps(generate(seed=3, width=64, height=48, founders=6, create=True, hunger=False)))
    w = World(spec, seed=1)
    run(w, build_minds(w, "rule"), 500)
    assert any(s["done"] for s in w.sites.values())
    assert w.snapshot()["sites"]
