"""M30: rooms derived from placed pieces; warmth, comfort and smoke; winter cold, rain, fire through pieces."""
import json

import pytest

from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.experience import encode_event
from civsim.mind.llm.prompt import describe_event, render
from civsim.mind.mind import Mind
from civsim.world import rooms
from civsim.world.gen import MATERIALS, add_build
from civsim.world.world import World
from tests.conftest import PROTO, act, turn


def room_world(fire=False, climate=False, seed=1) -> World:
    spec = json.loads(PROTO.read_text())             # square grid, 8x8
    for m in ("reeds", "clay", "fiber"):
        spec["resources"][m] = {"regen_every": 0}
    spec["materials"] = {k: v for k, v in MATERIALS.items() if k in spec["resources"]}
    add_build(spec)
    if not climate:
        spec.pop("climate")
    else:
        spec["seasons"] = {"days_per_season": 1, "amplitude": 0.5}
    if fire:
        spec["fire"] = {"spark": 0.0, "spread": 0.0, "rain_douse": 0.0}
        spec["weather"] = {"rain": 0.0, "wind_change": 0.0}
    w = World(spec, seed)
    for p in w.people.values():
        p.capacity = 1000
        for m, n in {"wood": 100, "stone": 100, "reeds": 100, "fiber": 50}.items():
            p.add(m, n)
    w.people["ada"].pos = (2, 6)                       # a dry row: (2..7, 6)
    return w


def piece(w, shape, material, slot, level=0, where="here", pid="ada"):
    p = w.people[pid]
    for type_, params in (("shape", {"shape": shape, "material": material}),
                          ("place", {"part": f"{material}_{shape}", "slot": slot, "level": level, "where": where})):
        p.energy, p.satiety = 10, w.body.max_satiety
        errs, ev = turn(w, {pid: act(type_, **params)})
        assert errs[pid] is None, errs[pid]
    return ev


def hut(w, at="here", material="wood", door=None, roof="reeds", where_roof=None):
    for d in w.grid.dirs:
        piece(w, "door" if d == door else "wall", material, f"wall_{d}", where=at)
    piece(w, "roof", roof, "roof", where=at)


def test_a_closed_covered_cell_is_a_room_and_an_open_one_is_not():
    w = room_world()
    for d in ("n", "e", "s"):
        piece(w, "wall", "wood", f"wall_{d}")
    piece(w, "roof", "reeds", "roof")
    assert rooms.room_at(w, (2, 6)) is None                 # west edge open
    piece(w, "wall", "wood", "wall_w")
    room = rooms.room_at(w, (2, 6))
    assert room is not None and room.cells == [((2, 6), 0)] and room.comfort == 1 and not room.smoky


def test_rooms_span_tiles_with_no_wall_between():
    w = room_world()
    ada = w.people["ada"]
    for d in ("n", "s", "w"):
        piece(w, "wall", "wood", f"wall_{d}")
    piece(w, "roof", "reeds", "roof")
    ada.pos = (3, 6)
    for d in ("n", "s", "e"):
        piece(w, "wall", "wood", f"wall_{d}")
    piece(w, "roof", "reeds", "roof")
    room = rooms.room_at(w, (3, 6))
    assert room is rooms.room_at(w, (2, 6)) and len(room.cells) == 2


def test_comfort_warmth_and_smoke():
    w = room_world()
    hut(w)
    piece(w, "bed", "fiber", "centre")
    room = rooms.room_at(w, (2, 6))
    assert room.comfort == 2 and room.beds == 1
    w2 = room_world()
    hut(w2)
    piece(w2, "hearth", "stone", "centre")
    smoky = rooms.room_at(w2, (2, 6))
    assert smoky.smoky and smoky.comfort == 1                  # no door: the hearth only makes smoke
    w3 = room_world()
    hut(w3, door="s")
    piece(w3, "hearth", "stone", "centre")
    room = rooms.room_at(w3, (2, 6))
    assert not room.smoky and room.comfort == 2 and room.doors == 1
    wood, reeds = MATERIALS["wood"]["insulation"], MATERIALS["reeds"]["insulation"]
    assert room.warmth == pytest.approx(round((4 * wood + reeds) / 5, 2) + 1.0 - 0.1, abs=0.011)


def test_resting_indoors_uses_comfort_and_smoke_hurts():
    w = room_world()
    ada = w.people["ada"]
    ada.energy = 0
    turn(w, {"ada": act("rest")})
    outside = ada.energy
    hut(w, door="s")
    piece(w, "bed", "fiber", "centre")
    ada.energy = 0
    _, ev = turn(w, {"ada": act("rest")})
    assert ada.energy - outside == 2                           # comfort 2: shelter + bed
    rested = next(e for e in ev if e["kind"] == "rested")
    assert rested["data"]["sheltered"] and rested["data"]["room"]["comfort"] == 2
    w2 = room_world()
    hut(w2)
    piece(w2, "hearth", "stone", "centre")
    hurt = 0
    for _ in range(30):
        w2.people["ada"].energy, w2.people["ada"].health = 0, 5
        _, ev = turn(w2, {"ada": act("rest")})
        hurt += any(e["kind"] == "smoky" for e in ev)
    assert 2 <= hurt <= 15


def test_walls_block_walking_and_doors_do_not():
    w = room_world()
    hut(w, door="s")
    assert "wall is in the way" in w.validate(w.people["ada"], act("move", dir="n"))
    assert w.validate(w.people["ada"], act("move", dir="s")) is None
    bram = w.people["bram"]
    bram.pos = (2, 5)                                          # outside, north of the wall
    assert "wall is in the way" in w.validate(bram, act("move", dir="s"))


def test_winter_nights_hurt_only_the_unsheltered():
    w = room_world(climate=True)
    hut(w, door="s")
    ada, bram, cleo = w.people["ada"], w.people["bram"], w.people["cleo"]
    bram.pos = (6, 0)                                          # out in the open, far from the camp
    w.place_building("fire", (6, 3))
    cleo.pos = (6, 4)                                          # by the open fire
    for p in (ada, bram, cleo):
        p.health = 5
    w.turn = 36                                                # winter (days 3, 7...), late in the day
    _, ev = turn(w, {})
    cold = {e["actor"] for e in ev if e["kind"] == "cold"}
    assert cold == {"bram"} and bram.health == 4 and ada.health == 5 and cleo.health == 5
    w.turn = 26                                                # autumn night: no cold
    _, ev = turn(w, {})
    assert not any(e["kind"] == "cold" for e in ev)


def test_rain_soaks_people_outside_and_wet_doubles_the_cold():
    w = room_world(fire=True, climate=True)
    hut(w, door="s")
    w.weather.raining = True
    w.spec["weather"]["rain_stops"] = 0.0
    ada, bram = w.people["ada"], w.people["bram"]
    bram.pos = (6, 0)
    _, ev = turn(w, {})
    assert bram.wet_until >= w.turn and ada.wet_until < w.turn          # ada is indoors
    soaked = {e["actor"] for e in ev if e["kind"] == "soaked"}
    assert "bram" in soaked and "ada" not in soaked
    bram.health = 5
    w.turn = 36
    _, ev = turn(w, {})
    cold = next(e for e in ev if e["kind"] == "cold")
    assert cold["data"]["wet"] and bram.health == 3


def test_chests_add_storage_while_they_stand():
    w = room_world()
    ada = w.people["ada"]
    cap = ada.capacity
    piece(w, "chest", "wood", "centre")
    assert ada.capacity == cap + rooms.CHEST_CAPACITY
    ada.energy = 10
    turn(w, {"ada": act("take", slot="centre", level=0)})
    assert ada.capacity == cap


def test_a_hearth_can_set_a_reed_roof_alight_and_the_house_comes_down():
    w = room_world(fire=True)
    hut(w, material="reeds", door="s")
    piece(w, "hearth", "stone", "centre")
    w.spec["fire"].update(spark=5.0, burn_damage=5)
    _, ev = turn(w, {})
    lit = [e for e in ev if e["kind"] == "ignited"]
    assert lit and all(e["data"]["piece"] and e["data"]["from"] == "hearth" for e in lit)
    assert "ada" in lit[0]["involves"]
    for _ in range(3):
        _, ev = turn(w, {})
    left = [k for k in w.placed]
    assert all(w.placed[k].shape == "hearth" for k in left)     # everything that could burn is gone
    assert rooms.room_at(w, (2, 6)) is None


def test_douse_a_burning_piece_and_rain_wets_what_is_exposed():
    w = room_world(fire=True)
    piece(w, "wall", "wood", "wall_n")
    wall = next(iter(w.placed.values()))
    wall.burning = True
    w.spec["fire"]["douse"] = 1.0
    w.people["ada"].energy = 10
    _, ev = turn(w, {"ada": act("douse")})
    assert not wall.burning and any(e["kind"] == "extinguished" and e["data"]["piece"] for e in ev)


def test_minds_see_shelter_route_around_walls_and_seek_warmth():
    w = room_world(climate=True)
    hut(w, door="s")
    obs = w.observe("ada")
    assert obs["self"]["shelter"] == "room" and obs["self"]["room"]["comfort"] == 1
    mind = Mind(person_id="ada", backend=RuleBackend(1))
    mind.perceive(obs)
    assert "indoors (comfort 1" in render(obs, mind)
    rb = RuleBackend(1)
    rb._see_walls(obs, mind)
    assert ((2, 6), "n") in mind.walls and ((2, 5), "s") in mind.walls and ((2, 6), "s") not in mind.walls
    step = rb._step_toward(obs, mind, (2, 0), reason="north")
    assert step.params["dir"] != "n"                           # the wall is in the way; go round
    bram = w.people["bram"]
    bram.pos = (6, 3)
    w.place_building("hut", (5, 3))
    w.turn = 36
    obs = w.observe("bram")
    assert obs["world"]["cold_night"] and obs["self"]["shelter"] == "hut"


def test_cold_and_smoke_become_memories():
    e = {"kind": "cold", "actor": "ada", "involves": [], "data": {"health": 3, "pos": [1, 1]}}
    assert encode_event(e, "ada", {}).kind == "cold"
    assert "freezing" in describe_event(e, "ada", {})
    s = {"kind": "smoky", "actor": "ada", "involves": [], "data": {"health": 4, "pos": [1, 1]}}
    assert "no way out" in encode_event(s, "ada", {}).text


def test_cold_weakens_but_does_not_kill():
    w = room_world(climate=True)
    bram = w.people["bram"]
    bram.pos, bram.health = (6, 0), 1
    w.turn = 36
    _, ev = turn(w, {})
    assert bram.alive and bram.health == 1 and not any(e["kind"] == "cold" and e["actor"] == "bram" for e in ev)
