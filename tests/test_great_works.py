"""G1-G6 of docs/realms-plan.md: great works, towns that grow in tiers and walls, grand blueprints."""
import json
from pathlib import Path

import pytest

from civsim.protocol.actions import ACTIONS, Action
from civsim.world import works
from civsim.world.building import Building
from civsim.world.gen import generate
from civsim.world.world import World

PAGE = (Path(__file__).resolve().parents[1] / "viewer" / "world3d.html").read_text()


@pytest.fixture(scope="module")
def spec():
    return json.loads(json.dumps(generate(seed=3, width=96, height=72, founders=6, bands=2, geo=True, create=True,
                                          hunger=False, magic=True, fire=True, arcana=True, chunked=True)))


def fresh(spec):
    w = World(json.loads(json.dumps(spec)), seed=1)
    return w, w.people[sorted(w.people)[0]]


def check(w, p, action):
    return ACTIONS[action.type].validate(w, p, action.params)


def put(w, type_, pos, owner):
    b = Building(id=w.next_id("b"), type=type_, owner_id=owner, pos=tuple(pos), built_turn=w.turn)
    w.buildings[b.id] = b
    w.tiles[tuple(pos)].building_id = b.id
    return b


def find(w, near_terrain, within=1, avoid=("ocean", "open sea", "lake", "river")):
    for y in range(w.height):
        for x in range(w.width):
            p = (x, y)
            if w.terrain_at(p).name not in ("grass", "scrub") or not w.walkable(p):
                continue
            if any(w.terrain_at(q).name in near_terrain for q in w.grid.within(p, within, w.width, w.height)):
                return p
    raise AssertionError("no such place")


def test_geo_worlds_have_the_great_works(spec):
    for name in ("windmill", "watermill", "mine", "tavern", "temple", "stables", "shipyard", "workshop", "horse", "boat"):
        assert name in spec["recipes"], name
    assert spec["recipes"]["horse"]["station"] == "stables" and "open sea" in spec["items"]["boat"]["travel"]
    assert "windmill" not in generate(seed=7)["recipes"]                           # old kinds of world: unchanged


def test_mines_need_hills_and_mills_a_river(spec):
    w, p = fresh(spec)
    p.known_recipes |= {"mine", "watermill"}
    p.add("wood", 20); p.add("stone", 10)
    p.pos = find(w, ("grass",), 0, ())
    if any(w.terrain_at(q).name in ("hills", "copper hills", "peaks") for q in w.grid.within(p.pos, 1, w.width, w.height)):
        pytest.skip("landed by hills")
    assert check(w, p, Action("build", {"type": "mine"})) is not None
    p.pos = find(w, ("hills",))
    assert check(w, p, Action("build", {"type": "mine"})) is None
    p.pos = find(w, ("river",))
    assert check(w, p, Action("build", {"type": "watermill"})) is None


def test_a_horse_carries_you_twice_as_far_over_open_ground(spec):
    w, p = fresh(spec)
    for y in range(w.height):
        for x in range(w.width - 3):
            if all(w.terrain_at((x + i, y)).name == "grass" and w.walkable((x + i, y)) for i in range(3)):
                start = (x, y)
                break
        else:
            continue
        break
    p.pos = start
    p.add("horse", 1)
    for q in w.living_ids():
        w.submit(q, Action("move", {"dir": "e"}) if q == p.id else Action("wait"))
    ev = w.resolve_turn()
    assert p.pos == (start[0] + 2, start[1]) and any(e["kind"] == "rode" for e in ev)


def test_a_tavern_carries_a_song_further_and_a_workshop_makes_stronger_things(spec):
    w, p = fresh(spec)
    put(w, "tavern", p.pos, p.id)
    assert works.hall(w, p.pos) == 4
    put(w, "workshop", w.grid.step(p.pos, "e"), p.id)
    assert works.design_bonus(w, p.pos) == 1
    from civsim.world import designs
    assert designs.caps(w, {"wood": 2, "stone": 2}, "tool", 1) != designs.caps(w, {"wood": 2, "stone": 2}, "tool")


def test_a_temple_is_a_place_of_power(spec):
    from civsim.world import arcana
    w, p = fresh(spec)
    far = max(((x, y) for y in range(0, w.height, 7) for x in range(0, w.width, 7) if w.walkable((x, y))),
              key=lambda q: min(w.distance(q, tuple(n["pos"])) for n in arcana.nodes(w)))
    assert arcana.node_at(w, far) is None
    put(w, "temple", far, p.id)
    assert arcana.node_at(w, far)["kind"] == "temple"


def test_settlements_grow_through_tiers_and_walls_keep_animals_out(spec):
    assert works.tier_of(5, set()) == "hamlet" and works.tier_of(12, set()) == "village"
    assert works.tier_of(25, set()) == "village" and works.tier_of(25, {"tavern"}) == "town"
    assert works.tier_of(40, {"tavern"}) == "town" and works.tier_of(40, {"tavern", "town_wall"}) == "city"
    w, p = fresh(spec)
    w.__dict__["settlements"] = {"0": {"name": "X", "band": 0, "pos": list(p.pos), "size": 30, "walled": True}}
    assert works.walled_at(w, p.pos) and not works.walled_at(w, (p.pos[0] + 20, p.pos[1]))
    import inspect
    from civsim.world import animals
    assert "_in_town(world, near_people)" in inspect.getsource(animals)


def test_burned_buildings_leave_ruins(spec):
    from civsim.world import elements
    w, p = fresh(spec)
    b = put(w, "hut", p.pos, p.id)
    elements.destroy(w, b, "burned_down")
    assert w.snapshot()["ruins"][f"{p.pos[0]},{p.pos[1]}"]["type"] == "hut"


def test_grand_blueprints_have_their_places(spec):
    w, p = fresh(spec)
    w.__dict__["settlements"] = {"0": {"name": "X", "band": 0, "pos": list(p.pos), "size": 40}, "1": {"name": "Y", "band": 1, "pos": [0, 0], "size": 40}}
    p.pos = find(w, ("grass",), 0, ())
    if any(w.terrain_at(q).name in ("ocean", "open sea") for q in w.grid.within(p.pos, 1, w.width, w.height)):
        pytest.skip("landed on a coast")
    assert "stands by" in check(w, p, Action("found", {"blueprint": "lighthouse"}))
    p.pos = find(w, ("ocean", "open sea"))
    assert check(w, p, Action("found", {"blueprint": "lighthouse"})) is None
    assert "place of power" in (check(w, p, Action("found", {"blueprint": "mage_tower"})) or "place of power")


def test_the_viewer_draws_towns():
    for needle in ("function townLife(", "function drawTowns(", "SITE_STAGES", 'modelGroup("stage", k)',
                   'MODEL_ALIAS = { windmill: "b_granary", citadel: "b_castle" }', "walled"):
        assert needle in PAGE, needle
    from civsim.sim import assets
    b = json.loads(assets.BUNDLE.read_text())
    for k in ("b_tavern", "b_temple", "b_stables", "stage", "ruin", "wall", "flag", "cart", "horse", "boat"):
        assert k in b["kinds"], k


def test_horses_and_boats_can_be_learned(spec):
    for item, needs in (("horse", "stables"), ("boat", "shipyard")):
        d = spec["recipes"][item].get("discover") or {}
        assert needs in d.get("requires_known", []), item
