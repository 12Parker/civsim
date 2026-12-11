"""B1-B3: buildings with uses, bridges and roads, settlements that grow (geo worlds only)."""
import json

import pytest

from civsim.protocol.actions import Action
from civsim.world import works
from civsim.world.building import Building
from civsim.world.gen import generate
from civsim.world.world import World


@pytest.fixture(scope="module")
def spec():
    return json.loads(json.dumps(generate(seed=6, width=160, height=120, founders=4, bands=2, geo=True, fire=True)))


def fresh(spec):
    w = World(json.loads(json.dumps(spec)), seed=1)
    return w, w.people[sorted(w.people)[0]]


def put(w, btype, pos, owner):
    b = Building(id=w.next_id("b"), type=btype, owner_id=owner, pos=tuple(pos), built_turn=w.turn)
    w.buildings[b.id] = b
    w.tiles[tuple(pos)].building_id = b.id
    return b


def turn(w, actions=None):
    for pid in w.living_ids():
        w.submit(pid, (actions or {}).get(pid, Action("wait")))
    return w.resolve_turn()


def test_geo_worlds_get_the_new_buildings_and_old_ones_dont(spec):
    assert {"well", "lumber_mill", "docks", "smithy", "watchtower", "bridge"} <= set(spec["recipes"]) and spec["works"]
    assert "well" not in generate(seed=7)["recipes"]


def test_wells_heal_mills_add_wood_towers_add_sight(spec):
    w, p = fresh(spec)
    put(w, "well", p.pos, p.id)
    p.health = 2
    turn(w, {p.id: Action("rest")})
    assert p.health == 3
    near = w.grid.step(p.pos, w.grid.dirs[0])
    put(w, "lumber_mill", near, p.id)
    assert works.gather_bonus(w, p.pos, "wood") == 1 and works.gather_bonus(w, p.pos, "stone") == 0
    before = len(w.observe(p.id)["visible_tiles"])
    tower = w.grid.step(p.pos, w.grid.dirs[3])
    put(w, "watchtower", tower, p.id)
    assert len(w.observe(p.id)["visible_tiles"]) > before


def test_a_smithy_saves_material(spec):
    w, p = fresh(spec)
    put(w, "smithy", w.grid.step(p.pos, w.grid.dirs[0]), p.id)
    p.known_recipes.add("stone_axe")
    p.inventory.clear()
    p.add("stone", 2), p.add("wood", 1)
    turn(w, {p.id: Action("craft", {"item": "stone_axe"})})
    assert p.count("stone_axe") == 1 and p.count("stone") == 1                  # one stone given back


def test_docks_need_a_shore_and_bridges_open_a_river(spec):
    w, p = fresh(spec)
    p.known_recipes |= {"docks", "bridge", "fishing_rod"}
    p.add("wood", 16), p.add("stone", 4)
    inland = next(pos for pos in sorted(w.tile_order) if w.terrain_at(pos).name == "grass"
                  and not any(w.terrain_at(q).name in works.SHORE for q in w.grid.within(pos, 1, w.width, w.height)))
    p.pos = inland
    assert "within 1 tiles" in w.validate(p, Action("build", {"type": "docks"}))
    bank, d = next((pos, d) for pos in sorted(w.tile_order) if w.walkable(pos) for d in w.grid.dirs
                   if w.in_bounds(w.grid.step(pos, d)) and w.terrain_at(w.grid.step(pos, d)).name == "river")
    p.pos = bank
    river = w.grid.step(bank, d)
    assert not w.walkable(river)
    events = turn(w, {p.id: Action("build", {"type": "bridge", "dir": d})})
    assert any(e["kind"] == "built" and e["data"]["type"] == "bridge" for e in events)
    assert w.walkable(river) and w.validate(p, Action("move", {"dir": d})) is None


def test_roads_wear_in_and_road_to_road_is_free(spec):
    w, p = fresh(spec)
    a = p.pos
    d = next(d for d in w.grid.dirs if w.walkable(w.grid.step(a, d)))
    back = w.grid.opposite[d]
    for _ in range(works.ROAD_STEPS):
        p.energy, p.satiety = 10, 10
        turn(w, {p.id: Action("move", {"dir": d})})
        turn(w, {p.id: Action("move", {"dir": back})})
    assert works.is_road(w, a) and works.is_road(w, w.grid.step(a, d))
    p.energy = 5
    turn(w, {p.id: Action("move", {"dir": d})})
    assert p.energy == 5                                                       # the step cost nothing
    assert list(a) in w.snapshot()["roads"]


def test_camps_grow_into_named_settlements(spec):
    w, p = fresh(spec)
    camp = next(b.pos for b in w.buildings.values())
    spots = [q for q in w.grid.within(camp, 3, w.width, w.height) if w.tiles[q].building_id is None][:works.SETTLEMENT_SIZE]
    for q in spots:
        put(w, "hut", q, p.id)
    while w.turn % 10:
        turn(w)
    turn(w)
    founded = [e for e in w.snapshot()["settlements"].values()]
    assert founded and founded[0]["size"] >= works.SETTLEMENT_SIZE and founded[0]["name"]
    assert w.observe(p.id)["self"]["home"]
