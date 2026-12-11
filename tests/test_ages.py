"""L6 of docs/longrun-plan.md: the bronze and iron ages, and medicine."""
import json

import pytest

from civsim.protocol.actions import ACTIONS, Action
from civsim.world.gen import generate
from civsim.world.world import World


@pytest.fixture(scope="module")
def spec():
    return json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, bands=2, fire=True, build=True,
                                          geo=True, arcana=True, magic=True, ages=True)))


def test_off_by_default(spec):
    assert "bronze" in spec["recipes"] and "iron_axe" in spec["items"]
    plain = generate(seed=3, width=48, height=36, founders=4, bands=2, fire=True, build=True, geo=True, arcana=True, magic=True)
    assert "bronze" not in plain["recipes"]


def test_each_age_is_found_from_the_one_before(spec):
    w = World(json.loads(json.dumps(spec)), seed=1)
    p = w.people[sorted(w.people)[0]]
    chain = [("copper", "gathered:tin", 2, "bronze"), ("bronze", "crafted:bronze", 1, "bronze_axe"),
             ("bronze_axe", "gathered:iron", 2, "wrought_iron"), ("wrought_iron", "crafted:wrought_iron", 1, "iron_axe")]
    for known, counter, n, found in chain:
        p.known_recipes.add(known)
        assert found not in p.known_recipes
        w.experience[p.id][counter] += n
        w._discover()
        assert found in p.known_recipes, found
    assert w.items["iron_axe"].gather_bonus["wood"] == 5 > w.items["bronze_axe"].gather_bonus["wood"]


def test_a_poultice_heals(spec):
    w = World(json.loads(json.dumps(spec)), seed=1)
    p = w.people[sorted(w.people)[0]]
    p.add("poultice", 1)
    assert ACTIONS["eat"].validate(w, p, {"item": "poultice"}) == "you are not hurt"
    p.health = 2
    for q in w.living_ids():
        w.submit(q, Action("eat", {"item": "poultice"}) if q == p.id else Action("wait"))
    ev = w.resolve_turn()
    assert p.health == 5 and p.count("poultice") == 0 and any(e["kind"] == "healed" for e in ev)


def test_under_sail_a_step_on_water_goes_two_tiles(spec):
    w = World(json.loads(json.dumps(spec)), seed=1)
    assert "sailboat" in w.recipes and "sailing" in w.items["sailboat"].properties
    p = w.people[sorted(w.people)[0]]
    seas = set(w.items["sailboat"].travel)
    for pos in sorted(w.tiles):
        for d in w.grid.dirs:
            a = w.grid.step(pos, d)
            b = w.grid.step(a, d) if w.in_bounds(a) else None
            if b and w.in_bounds(b) and {w.terrain_at(x).name for x in (pos, a, b)} <= seas:
                break
        else:
            continue
        break
    p.pos = pos
    p.add("sailboat", 1)
    for q in w.living_ids():
        w.submit(q, Action("move", {"dir": d}) if q == p.id else Action("wait"))
    ev = w.resolve_turn()
    assert p.pos == b and any(e["kind"] == "sailed" for e in ev)


def test_a_cart_lets_you_carry_more_while_you_have_it(spec):
    w = World(json.loads(json.dumps(spec)), seed=1)
    p = w.people[sorted(w.people)[0]]
    base = p.capacity
    p.add("cart", 1)
    for q in w.living_ids():
        w.submit(q, Action("wait"))
    w.resolve_turn()
    assert p.capacity == base + 10
    p.remove("cart", 1)
    for q in w.living_ids():
        w.submit(q, Action("wait"))
    w.resolve_turn()
    assert p.capacity == base
