"""B1: the crafting book for the played person (/craftbook; play: craft, make, design)."""
import pytest

from civsim.sim import craftbook
from civsim.sim.live import LiveSim
from civsim.sim.runner import LLMOptions, build_minds
from civsim.world.world import World
from tests.conftest import PROTO


@pytest.fixture
def sim(tmp_path):
    w = World.from_file(PROTO, seed=1)
    s = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    s.step_once()
    yield s
    s.stop(save=False)


def test_the_book_puts_what_you_can_make_first_and_says_what_is_missing():
    w = World.from_file(PROTO, seed=1)
    me = w.people["ada"]
    me.known_recipes = {"stone_axe", "hut"} & set(w.recipes) or {sorted(w.recipes)[0]}
    me.inventory.clear()
    axe = w.recipes.get("stone_axe")
    if axe is not None:
        for k, n in axe.cost.items():
            me.add(k, n)
    b = craftbook.book(w, "ada")
    first = b["recipes"][0]
    assert first["ready"] and first["error"] is None and first["lacking"] == {}
    for e in b["recipes"]:
        assert e["category"] in craftbook.CATEGORIES
        if not e["known"]:
            assert not e["ready"] and "teachers" in e
        elif not e["ready"]:
            assert e["error"]
    assert [e["ready"] for e in b["recipes"]] == sorted((e["ready"] for e in b["recipes"]), reverse=True)


def test_teachers_nearby_are_named_for_what_you_dont_know():
    w = World.from_file(PROTO, seed=1)
    me, other = w.people["ada"], next(p for p in w.people.values() if p.id != "ada")
    name = sorted(r for r, x in w.recipes.items() if x.kind == "item")[0]
    me.known_recipes.discard(name)
    other.known_recipes.add(name)
    other.pos = me.pos
    e = next(e for e in craftbook.book(w, "ada")["recipes"] if e["name"] == name)
    assert {"id": other.id, "name": other.name} in e["teachers"]


def test_craft_from_the_book_queues_several(sim):
    me = sim.world.people["ada"]
    name = next(n for n, r in sim.world.recipes.items() if r.kind == "item" and not r.needs
                and not getattr(r, "station", ""))
    me.known_recipes.add(name)
    for k, n in sim.world.recipes[name].cost.items():
        me.add(k, n * 3)
    sim.control({"play": {"as": "ada"}})
    book = sim.craft_book()
    assert any(e["name"] == name and e["ready"] for e in book["recipes"])
    out = sim.control({"play": {"craft": name, "count": 3}})
    assert out["play_result"] == {"ok": True, "doing": "craft"}
    h = sim.minds["ada"].backend
    assert h.choice.type == "craft" and len(h.queue) == 2
    with pytest.raises(ValueError):
        sim.control({"play": {"craft": "no_such_thing"}})


def test_the_viewer_has_a_crafting_panel():
    from civsim.sim.replay import VIEWER_3D
    page = VIEWER_3D.read_text()
    assert 'id="craft"' in page and "fetch(\"/craftbook\")" in page and "function drawCraft" in page
