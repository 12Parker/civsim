"""M12: magic as another kind of craft: essence, arcane materials, spells invented, taught and cast."""
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.world import animals as A
from civsim.world import gen
from civsim.world.world import World


def world():
    return World(gen.generate(seed=7, magic=True))


def solo(w, pid, action):
    errs = {p: w.submit(p, action if p == pid else Action("wait")) for p in w.living_ids()}
    return errs[pid], w.resolve_turn()


def person(w):
    pid = sorted(w.people)[0]
    w.people[pid].inventory = {}
    return pid, w.people[pid]


def test_magic_is_off_unless_the_world_has_it():
    w = World(gen.generate(seed=7))
    pid, p = person(w)
    assert "standing stones" not in {t.terrain for t in w.tiles.values()}
    assert "no magic" in w.validate(p, Action("cast", {"spell": "mending"}))


def test_spells_are_invented_from_arcane_materials():
    w = world()
    pid, p = person(w)
    assert any(t.terrain == "standing stones" and t.resources.get("essence") for t in w.tiles.values())
    p.inventory = {"essence": 1, "herbs": 1}
    err, events = solo(w, pid, Action("invent", {"materials": {"essence": 1, "herbs": 1}, "name": "the green word"}))
    ev = next(e for e in events if e["kind"] == "invented")
    assert ev["data"]["recipe"] == "mending" and "mending" in p.known_recipes
    assert p.count("essence") == 1                      # learning a spell doesn't use the materials


def test_mending_heals_and_uses_its_materials():
    w = world()
    a, b = sorted(w.people)[:2]
    w.people[b].pos = w.people[a].pos
    w.people[a].known_recipes.add("mending")
    w.people[a].inventory = {"essence": 1, "herbs": 1}
    w.people[b].health = 2
    err, events = solo(w, a, Action("cast", {"spell": "mending", "target": b}))
    assert err is None and w.people[b].health == 4 and w.people[a].inventory.get("essence", 0) == 0
    assert any(e["kind"] == "spell_cast" for e in events)


def test_quickening_grows_food_and_far_sight_reveals_land():
    w = world()
    pid, p = person(w)
    p.known_recipes |= {"quickening", "far_sight"}
    p.inventory = {"essence": 4, "berries": 1, "obsidian": 1}
    before = sum(t.resources.get("berries", 0) for t in w.tiles_within(p.pos, 1))
    solo(w, pid, Action("cast", {"spell": "quickening"}))
    assert sum(t.resources.get("berries", 0) for t in w.tiles_within(p.pos, 1)) > before
    p.energy = 10
    solo(w, pid, Action("cast", {"spell": "far_sight"}))
    m = Mind(person_id=pid, backend=None)
    m.perceive(w.observe(pid))
    assert len(m.seen) > 60                            # far beyond normal sight
    assert "visions" not in w.observe(pid)             # shown once


def test_beast_calming_keeps_wolves_away_and_rule_minds_use_it():
    w = world()
    pid, p = person(w)
    wolf = A.spawn(w, "wolf", next(q for q in w.neighbors(p.pos) if w.walkable(q)))
    wolf.satiety = 1
    p.known_recipes.add("beast_calming")
    p.inventory = {"essence": 1, "hide": 1}
    m = Mind(person_id=pid, backend=RuleBackend(1))
    act = m.decide(w.observe(pid))
    assert act.type == "cast" and act.params["spell"] == "beast_calming"
    solo(w, pid, act)
    assert wolf.calm_until > w.turn
    w.spec["animals"]["wolf"] = dict(w.spec["animals"]["wolf"], bold=1.0)
    for _ in range(3):
        _, events = solo(w, pid, Action("wait"))
        assert not any(e["kind"] == "attacked" for e in events)


def test_spells_can_be_taught():
    w = world()
    a, b = sorted(w.people)[:2]
    w.people[b].pos = w.people[a].pos
    w.people[a].known_recipes.add("beast_calming")
    solo(w, a, Action("talk", {"to": b, "topic": "beast_calming"}))
    assert "beast_calming" in w.people[b].known_recipes


def test_curious_minds_pick_up_strange_materials():
    w = world()
    pid, p = person(w)
    p.pos = next(pos for pos, t in w.tiles.items() if t.terrain == "standing stones")
    m = Mind(person_id=pid, backend=RuleBackend(1))
    m.perceive(w.observe(pid))
    a = m.backend._curiosity(w.observe(pid), m)
    assert a.type == "gather" and a.params["resource"] == "essence"
