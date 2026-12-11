"""K5 of docs/creation-plan.md: people change the land, and the world remembers."""
import json

import pytest

from civsim.protocol.actions import Action
from civsim.world.gen import generate
from civsim.world.world import World


@pytest.fixture(scope="module")
def spec():
    return json.loads(json.dumps(generate(seed=3, width=96, height=72, founders=4, geo=True, create=True, hunger=False)))


def fresh(spec, lazy=False):
    sp = json.loads(json.dumps(spec))
    if lazy:
        sp["chunks"].update(dormant_after=20, lazy=True, active_margin=1)
    w = World(sp, seed=1)
    return w, w.people[sorted(w.people)[0]]


def next_to(w, p, here_ok, there_ok):
    for pos in sorted(w.tile_order) if not w._lazy else [(x, y) for y in range(w.height) for x in range(w.width)]:
        if not w.walkable(pos) or not here_ok(pos):
            continue
        for d in w.grid.dirs:
            n = w.grid.step(pos, d)
            if w.in_bounds(n) and there_ok(n):
                p.pos = pos
                return d, n
    raise AssertionError("no such place")


def turn(w, pid, action):
    for q in w.living_ids():
        w.submit(q, action if q == pid else Action("wait"))
    return w.resolve_turn()


@pytest.mark.parametrize("lazy", [False, True])
def test_clearing_forest_makes_grass_gives_wood_and_is_remembered(spec, lazy):
    w, p = fresh(spec, lazy)
    d, n = next_to(w, p, lambda q: True, lambda q: w.terrain_at(q).name == "forest" and w.tiles[q].building_id is None)
    p.inventory.clear()
    ev = turn(w, p.id, Action("shape_land", {"work": "clear", "dir": d}))
    assert any(e["kind"] == "land_changed" for e in ev)
    assert w.terrain_at(n).name == "grass" and p.count("wood") == 3
    assert w.snapshot()["landwork"][f"{n[0]},{n[1]}"]["now"] == "grass"


def test_channels_must_start_from_water_and_ponds_hold_water(spec):
    w, p = fresh(spec)
    water = {"river", "lake", "ocean", "open sea", "ford"}
    d, n = next_to(w, p, lambda q: True, lambda q: w.terrain_at(q).name == "grass"
                   and not any(w.terrain_at(m).name in water for m in w.neighbors(q)))
    assert "start from water" in w.validate(p, Action("shape_land", {"work": "dig", "dir": d}))
    turn(w, p.id, Action("shape_land", {"work": "pond", "dir": d}))
    assert w.terrain_at(n).name == "lake" and not w.walkable(n)


def test_old_worlds_cannot_be_reshaped():
    from tests.conftest import PROTO
    w = World.from_file(PROTO, seed=1)
    assert "can't be reshaped" in w.validate(w.people["ada"], Action("shape_land", {"work": "clear", "dir": "e"}))
