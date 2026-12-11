"""Writing, libraries and climbing (asked for by the people of the realms run)."""
import json
from pathlib import Path

import pytest

from civsim.protocol.actions import ACTIONS, Action
from civsim.world import height, writing
from civsim.world.building import Building
from civsim.world.gen import generate
from civsim.world.world import World

PAGE = (Path(__file__).resolve().parents[1] / "viewer" / "world3d.html").read_text()


@pytest.fixture(scope="module")
def spec():
    return json.loads(json.dumps(generate(seed=3, width=96, height=72, founders=6, bands=2, geo=True, create=True,
                                          hunger=False, fire=True, chunked=True)))


def fresh(spec):
    w = World(json.loads(json.dumps(spec)), seed=1)
    return w, w.people[sorted(w.people)[0]], w.people[sorted(w.people)[1]]


def check(w, p, a):
    return ACTIONS[a.type].validate(w, p, a.params)


def act(w, pid, action):
    for q in w.living_ids():
        err = w.submit(q, action if q == pid else Action("wait"))
        if q == pid:
            assert err is None, err
    return w.resolve_turn()


def test_geo_worlds_can_write_and_climb(spec):
    assert spec["writing"] and "library" in spec["recipes"] and "climbing_gear" in spec["recipes"]
    assert all(k in spec["resources"] for k in spec["recipes"]["climbing_gear"]["cost"])   # raw materials only
    assert "writing" not in generate(seed=7)                                                 # old kinds unchanged


def test_a_manual_teaches_its_reader(spec):
    w, a, b = fresh(spec)
    recipe = next(r for r in sorted(a.known_recipes) if r not in b.known_recipes)
    assert check(w, a, Action("write", {"title": "x", "text": "y"})) is not None            # nothing to write on
    a.add("reeds", 2); a.add("berries", 1)
    assert check(w, a, Action("write", {"title": "x", "text": "y", "kind": "manual", "teaches": "castle_of_dreams"})) is not None
    ev = act(w, a.id, Action("write", {"title": "How to", "text": "Like this.", "kind": "manual", "teaches": recipe}))
    bid = next(e["data"]["id"] for e in ev if e["kind"] == "wrote")
    assert a.count(bid) == 1 and a.count("reeds") == 0 and a.count("berries") == 0
    a.remove(bid, 1); b.add(bid, 1)
    ev = act(w, b.id, Action("read", {"book": bid}))
    assert recipe in b.known_recipes and next(e for e in ev if e["kind"] == "read")["data"]["learned"] == recipe


def test_a_library_lets_anyone_read_what_is_shelved(spec):
    w, a, b = fresh(spec)
    lib = Building(id=w.next_id("b"), type="library", owner_id=a.id, pos=a.pos, built_turn=0)
    w.buildings[lib.id] = lib
    a.add("fiber", 2); a.add("ochre", 1)
    ev = act(w, a.id, Action("write", {"title": "My days", "text": "The winter was long.", "kind": "journal"}))
    bid = next(e["data"]["id"] for e in ev if e["kind"] == "wrote")
    assert check(w, b, Action("read", {"book": bid})) is not None or w.distance(b.pos, a.pos) <= 1
    act(w, a.id, Action("shelve", {"book": bid}))
    assert a.count(bid) == 0 and writing.libraries(w)[lib.id] == [bid]
    b.pos = a.pos
    assert check(w, b, Action("read", {"book": bid})) is None
    assert bid in w.observe(b.id)["self"]["books"]["library"]
    snap = w.snapshot()
    assert snap["books"][bid]["where"] == lib.id and snap["libraries"][lib.id] == [bid]


def test_climbing_gear_gets_you_up_cliffs_and_summits_are_remembered(spec):
    w, a, b = fresh(spec)
    cliff = None
    for y in range(w.height):
        for x in range(w.width):
            p = (x, y)
            if not w.walkable(p):
                continue
            for d in w.grid.dirs:
                q = w.grid.step(p, d)
                if w.in_bounds(q) and w.walkable(q) and height.CLIFF_M < height.metres(w, q) - height.metres(w, p) < height.GEAR_CLIFF_M:
                    cliff = (p, q)
                    break
            if cliff:
                break
        if cliff:
            break
    if cliff:
        a.pos = cliff[0]
        assert "cliff" in height.move_error(w, a, cliff[1])
        a.add(height.GEAR, 1)
        assert height.move_error(w, a, cliff[1]) is None
    peak = next(lm for lm in w.spec["landmarks"] if lm["kind"] == "peak")
    a.pos = tuple(peak["pos"])
    height._summit(w, a)
    assert w.snapshot()["summits"][peak["id"]]["by"] == a.id
    b.pos = tuple(peak["pos"])
    height._summit(w, b)
    assert w.snapshot()["summits"][peak["id"]]["by"] == a.id                               # the first is kept


def test_minds_and_viewer_know_about_books_and_summits(spec):
    w, a, b = fresh(spec)
    from civsim.mind.llm.plan_prompt import plan_system
    o = w.observe(a.id)
    assert "books" in o["self"] and '"do": "write"' in plan_system(o) and '"do": "climb"' in plan_system(o)
    for needle in ("<h3>Books (", "<h3>Summits (", "b_library"):
        assert needle in PAGE, needle
    from civsim.sim.replay import FIRSTS
    assert FIRSTS["wrote"] == "book" and FIRSTS["summit"] == "summit"


def test_rule_bots_write_and_learn_from_books(spec):
    from civsim.sim.runner import build_minds, run
    w = World(json.loads(json.dumps(spec)), seed=1)
    kinds = {}

    class L:
        light_every = 0

        def turn(self, turn, obs, actions, events, h, minds=None, snapshot=None):
            for e in events:
                kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    run(w, build_minds(w, "rule"), 600, L())
    assert kinds.get("wrote", 0) >= 3, kinds.get("wrote")
