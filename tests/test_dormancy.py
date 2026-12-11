"""W3: dormant chunks. Only the world near people runs; sleeping chunks catch up when people return."""
import json
import pickle

import pytest

from civsim.sim.runner import build_minds, step
from civsim.world import dormancy
from civsim.world.gen import generate
from civsim.world.world import World

SPEC = generate(seed=8, width=96, height=72, founders=3, bands=1, chunked=True, dormant=True)


def world(dormant=True, seed=1) -> World:
    spec = json.loads(json.dumps(SPEC))
    if not dormant:
        spec["chunks"].pop("dormant_after")
    return World(spec, seed)


def far_chunk(w):
    people = {dormancy.chunk_of(w, p.pos) for p in w.people.values()}
    st = dormancy._state(w)
    return max(st, key=lambda c: min(abs(c[0] - q[0]) + abs(c[1] - q[1]) for q in people))


def chunk_tiles(w, c):
    size = 32
    return [w.tiles[(x, y)] for y in range(c[1] * size, min(w.height, (c[1] + 1) * size))
            for x in range(c[0] * size, min(w.width, (c[0] + 1) * size))]


def deplete(w, c):
    for t in chunk_tiles(w, c):
        for res in ("berries", "wood", "roots", "fiber", "reeds"):
            if t.max_resources.get(res, 0) > 1:
                t.resources[res] = 1


def total(w, c):
    return sum(t.resources.get(r, 0) for t in chunk_tiles(w, c) for r in ("berries", "wood", "roots", "fiber", "reeds"))


def test_far_chunks_fall_asleep_and_stop_growing():
    w = world()
    c = far_chunk(w)
    deplete(w, c)
    for _ in range(25):
        w.resolve_turn()
    assert c in dormancy.asleep(w)
    assert len(dormancy.ticking_tiles(w)) < len(w.tile_order)
    before = total(w, c)
    for _ in range(30):
        w.resolve_turn()
    assert total(w, c) == before                                   # asleep: nothing grows


def test_catching_up_matches_running_every_turn_within_tolerance():
    ran, caught = [], []
    for seed in (1, 2, 3):
        a = world(dormant=False, seed=seed)
        b = world(dormant=True, seed=seed)
        c = far_chunk(a)
        for w in (a, b):
            deplete(w, c)
        start = total(a, c)
        for _ in range(200):
            a.resolve_turn()
            b.resolve_turn()
        s = dormancy._state(b)[c]
        assert s["asleep"] is not None
        dormancy.catch_up(b, c, s["asleep"], b.turn)
        ran.append(total(a, c) - start)
        caught.append(total(b, c) - start)
    assert sum(ran) > 100                                        # real regrowth happened
    assert sum(caught) == pytest.approx(sum(ran), rel=0.2)       # within 20% over 3 seeds


def test_people_wake_a_chunk_and_it_catches_up_once():
    w = world()
    c = far_chunk(w)
    deplete(w, c)
    for _ in range(120):
        for p in w.people.values():                    # nobody acts here; keep them from starving
            p.satiety = w.body.max_satiety
        w.resolve_turn()
    assert c in dormancy.asleep(w)
    slept = total(w, c)
    walker = next(iter(w.people.values()))
    walker.pos = next(t.pos for t in chunk_tiles(w, c) if w.walkable(t.pos))
    w.resolve_turn()
    assert c not in dormancy.asleep(w) and total(w, c) > slept


def test_fire_keeps_a_chunk_awake():
    w = world()
    c = far_chunk(w)
    spot = next(t.pos for t in chunk_tiles(w, c) if w.terrain_by_name[t.terrain].buildable)
    b = w.place_building("hut", spot)
    b.burning = True
    for _ in range(30):
        w.resolve_turn()
        b.burning = True
    assert c not in dormancy.asleep(w)


def test_dormant_runs_reproduce_and_checkpoint():
    def run(w):
        minds = build_minds(w, "rule")
        for _ in range(150):
            step(w, minds)
        return w
    a, b = run(world(seed=4)), run(world(seed=4))
    assert a.state_hash() == b.state_hash() and dormancy.asleep(a) == dormancy.asleep(b)
    c = pickle.loads(pickle.dumps(a))
    assert c.state_hash() == a.state_hash() and dormancy.asleep(c) == dormancy.asleep(a)


def test_without_dormant_after_nothing_sleeps():
    w = world(dormant=False)
    for _ in range(30):
        w.resolve_turn()
    assert dormancy.asleep(w) == [] and dormancy.ticking_tiles(w) is w.tile_order


# ---------------------------------------------------------------- W4: animal populations

ANIMAL_SPEC = generate(seed=8, width=96, height=72, founders=3, bands=1, chunked=True, dormant=True)


def animal_world(seed=1):
    return World(json.loads(json.dumps(ANIMAL_SPEC)), seed)


def test_animals_in_a_sleeping_chunk_become_counts_and_return_on_waking():
    w = animal_world()
    c = far_chunk(w)
    there = sum(1 for a in w.animals.values() if a.alive and dormancy.chunk_of(w, a.pos) == c)
    for _ in range(25):
        w.resolve_turn()
    assert c in dormancy.asleep(w)
    assert not any(a.alive and dormancy.chunk_of(w, a.pos) == c for a in w.animals.values())
    held = dormancy._state(w)[c].get("animals", {})
    assert sum(held.values()) > 0 and there > 0
    assert sum(dormancy.sleeping_counts(w).values()) >= sum(held.values())
    for p in w.people.values():
        p.satiety = w.body.max_satiety
    walker = next(iter(w.people.values()))
    walker.pos = next(t.pos for t in chunk_tiles(w, c) if w.walkable(t.pos))
    w.resolve_turn()
    back = [a for a in w.animals.values() if a.alive and dormancy.chunk_of(w, a.pos) == c]
    assert back and "animals" not in dormancy._state(w)[c]
    from civsim.world.animals import rules
    assert all(w.tiles[a.pos].terrain in rules(w, a.species)["habitat"] for a in back)


def test_the_population_model_neither_explodes_nor_empties():
    import random as _r
    w = animal_world()
    c = far_chunk(w)
    caps = {sp: dormancy.carrying(w, c, sp) for sp in w.spec["animals"]}
    grown = dormancy.populations(w, c, {"deer": 2, "rabbit": 2}, 1500, _r.Random(1))
    assert grown["deer"] >= caps["deer"] * 0.6 and grown["deer"] <= caps["deer"] * 1.2 + 1
    starved = dormancy.populations(w, c, {"wolf": 10}, 1500, _r.Random(1))
    assert starved.get("wolf", 0) < 10                       # wolves without prey decline
    mixed = dormancy.populations(w, c, {"deer": 20, "rabbit": 20, "wolf": 3}, 1500, _r.Random(2))
    assert mixed.get("deer", 0) > 0 and mixed.get("rabbit", 0) > 0
    assert all(v <= caps[sp] * 1.2 + 1 for sp, v in mixed.items())
