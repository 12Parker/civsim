"""Upbringing: children come of age knowing some of their parents' recipes (life.upbringing, off by default)."""
from civsim.world import gen, lifecycle
from civsim.world.world import World


def grown_child(upbringing):
    w = World(gen.generate(seed=3, width=32, height=24))
    w.life = type(w.life)(**{**w.life.__dict__, "upbringing": upbringing})
    a, b, c = sorted(w.people)[:3]
    child = w.people[c]
    child.parents = (a, b)
    child.known_recipes = set()
    child.base_capacity = w.life.child_capacity
    child.born_turn = w.turn - 10_000                 # old enough to come of age, young enough not to die of it
    child.genome["metabolism"] = 1.0
    w.life = type(w.life)(**{**w.life.__dict__, "lifespan": 1_000_000})
    w.people[a].known_recipes = {"hut", "raft", "basket"}
    w.people[b].known_recipes = {"hut", "spear"}
    return w, child


def test_off_by_default_nothing_is_learned_at_coming_of_age():
    w, child = grown_child(0)
    lifecycle.tick(w)
    assert child.base_capacity == 20 and child.known_recipes == set()


def test_child_comes_of_age_knowing_parents_recipes_shared_ones_first():
    w, child = grown_child(2)
    lifecycle.tick(w)
    assert len(child.known_recipes) == 2
    assert "hut" in child.known_recipes                # both parents know it
    assert child.known_recipes <= {"hut", "raft", "basket", "spear"}
    ev = [e for e in w._events if e.kind == "learned_recipe" and e.actor == child.id]
    assert len(ev) == 2 and all(e.data["upbringing"] for e in ev)


def test_upbringing_needs_living_parents():
    w, child = grown_child(3)
    for q in child.parents:
        w.people[q].alive = False
    lifecycle.tick(w)
    assert child.known_recipes == set()


def test_society_worlds_turn_it_on():
    spec = gen.generate(seed=3, width=32, height=24, society=True)
    assert spec["life"]["upbringing"] == 3
    assert "upbringing" not in gen.generate(seed=3, width=32, height=24)["life"]
