"""K1 of docs/creation-plan.md: open crafting. The maker proposes; the world approves within limits."""
import json

import pytest

from civsim.protocol.actions import Action
from civsim.world import designs as D
from civsim.world.gen import generate
from civsim.world.world import World


@pytest.fixture
def world():
    spec = json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=3, create=True, hunger=False, fire=True)))
    return World(spec, seed=1)


def act(w, pid, action):
    for q in w.living_ids():
        w.submit(q, action if q == pid else Action("wait"))
    return w.resolve_turn()


def carrying(w, **items):
    p = w.people[sorted(w.people)[0]]
    p.inventory.clear()
    for k, v in items.items():
        p.add(k, v)
    return p


def test_the_world_trims_a_proposal_to_what_the_materials_allow(world):
    p = carrying(world, flint=2, wood=1, fiber=1)
    ev = act(world, p.id, Action("design", {"materials": {"flint": 2, "wood": 1, "fiber": 1}, "form": "blade",
                                            "name": "Edgewood", "traits": {"cuts": 4, "floats": 2, "magic": 1}}))
    d = next(e for e in ev if e["kind"] == "designed")["data"]
    assert d["traits"] == {"cuts": 2} and set(d["trimmed"]) == {"cuts", "floats", "magic"}
    assert "can't do that" in d["trimmed"]["floats"] and p.count("d:1") == 1 and p.count("flint") == 0
    assert world.designs["d:1"]["proposal"]["traits"]["cuts"] == 4                 # what the mind thought it made
    assert world.gather_amount(p, "wood") >= 2                                     # it really cuts


def test_without_a_proposal_the_table_decides_and_useless_things_are_refused(world):
    p = carrying(world, reeds=4, fiber=2, stone=2)
    assert "wouldn't do anything" in world.validate(p, Action("design", {"materials": {"stone": 2}, "form": "lens", "name": "x"}))
    act(world, p.id, Action("design", {"materials": {"reeds": 4, "fiber": 2}, "form": "frame", "name": "Reed float"}))
    d = world.designs["d:1"]
    assert d["traits"]["floats"] >= 2 and d["proposal"] is None
    assert "river" in world.can_cross(p)


def test_designs_are_made_again_taught_and_improved(world):
    a = carrying(world, flint=6, wood=3, fiber=2)
    b = world.people[sorted(world.people)[1]]
    b.pos = a.pos
    act(world, a.id, Action("design", {"materials": {"flint": 1, "wood": 1}, "form": "blade", "name": "Knife"}))
    act(world, a.id, Action("make", {"design": "d:1"}))
    assert a.count("d:1") == 2
    ev = act(world, a.id, Action("talk", {"to": b.id, "topic": "d:1", "message": "Watch."}))
    assert any(e["kind"] == "learned_design" for e in ev) and "d:1" in D.known(b)
    ev = act(world, a.id, Action("design", {"materials": {"flint": 3, "wood": 1, "fiber": 1}, "form": "blade",
                                            "name": "Knife II", "base": "d:1"}))
    assert any(e["kind"] == "improved" for e in ev) and world.designs["d:2"]["version"] == 2
    assert "d:1" in world.snapshot()["designs"] and "proposal" not in world.snapshot()["designs"]["d:1"]


def test_old_worlds_have_no_open_crafting():
    from tests.conftest import PROTO
    w = World.from_file(PROTO, seed=1)
    p = w.people["ada"]
    assert "no open crafting" in w.validate(p, Action("design", {"materials": {"wood": 1}, "form": "tool", "name": "x"}))
    assert "designs" not in w.snapshot()
