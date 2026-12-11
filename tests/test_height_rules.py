"""T4 of docs/terrain-plan.md: climbing costs energy, cliffs stop you, the high cold bites, height shows you more."""
import json

import pytest

from civsim.protocol.actions import Action
from civsim.world import height
from civsim.world.gen import generate
from civsim.world.world import World


@pytest.fixture(scope="module")
def spec():
    return json.loads(json.dumps(generate(seed=3, width=96, height=72, founders=4, geo=True, fire=True)))


def fresh(spec):
    w = World(json.loads(json.dumps(spec)), seed=1)
    return w, w.people[sorted(w.people)[0]]


def step_to(w, p, target_dir):
    others = [q for q in w.living_ids() if q != p.id]
    err = w.submit(p.id, Action("move", {"dir": target_dir}))
    for q in others:
        w.submit(q, Action("wait"))
    w.resolve_turn()
    return err


def test_peaks_and_glaciers_can_be_climbed_in_geo_worlds(spec):
    assert spec["terrain"]["P"]["walkable"] and spec["terrain"]["K"]["walkable"]
    assert not generate(seed=7)["terrain"]["P"]["walkable"]                 # old worlds keep their walls


def test_climbing_costs_energy_and_cliffs_stop_you(spec):
    w, p = fresh(spec)
    d = w.grid.dirs[0]
    target = w.grid.step(p.pos, d)
    w.tiles[target]                                                        # make sure the tile exists
    w._metres = {p.pos: 100.0, target: 260.0}                              # a 160 m climb
    w.terrain_by_name[w.tiles[target].terrain].walkable or pytest.skip("first neighbour isn't walkable")
    before = p.energy
    assert step_to(w, p, d) is None
    assert p.pos == target and p.energy <= before - 2                     # the step, and the climb
    back = w.grid.step(p.pos, d)
    w._metres[back] = 900.0                                               # a 640 m cliff
    err = w.validate(p, Action("move", {"dir": d}))
    assert err and "cliff" in err


def test_high_ground_shows_more(spec):
    w, p = fresh(spec)
    low = len(w.observe(p.id)["visible_tiles"])
    w._metres = {p.pos: 2100.0}
    obs = w.observe(p.id)
    assert obs["self"]["altitude_m"] == 2100 and len(obs["visible_tiles"]) > low


def test_the_high_cold_bites_unless_you_are_warm_or_sheltered(spec):
    w, p = fresh(spec)
    for b in list(w.buildings.values()):                                  # no hut or fire to hide by
        w.buildings.pop(b.id)
        w.tiles[b.pos].building_id = None
    w._temps = {p.pos: 0.05}
    p.health = 5
    while w.turn % height.COLD_EVERY != height.COLD_EVERY - 1:
        w.resolve_turn()
    w.resolve_turn()
    assert p.health == 4
    p.add("hide", 1)
    for _ in range(height.COLD_EVERY):
        w.resolve_turn()
    assert p.health >= 4 - 0                                              # hide keeps them warm (food upkeep aside)


def test_rule_bots_still_live_on_geo_worlds(spec):
    from civsim.sim.runner import build_minds, run
    w, _ = fresh(spec)
    minds = build_minds(w, "rule")
    run(w, minds, 300)
    assert len(w.living_ids()) >= len(w.people) // 2
