"""M10: crafting by material properties, invention, rafts and canoes, dropping things, building spacing."""
from civsim.mind.backends.planner_bot import PlannerBackend
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.world import gen
from civsim.world.world import World
from tests.test_planner import Scripted, plan


def world():
    return World(gen.generate(seed=3, width=32, height=24))


def solo(w, pid, action):
    errs = {p: w.submit(p, action if p == pid else Action("wait")) for p in w.living_ids()}
    return errs[pid], w.resolve_turn()


def person(w):
    pid = sorted(w.people)[0]
    p = w.people[pid]
    p.inventory = {}
    return pid, p


def test_any_material_with_the_right_quality_will_do():
    w = world()
    pid, p = person(w)
    p.known_recipes.add("spear")
    p.inventory = {"flint_knife": 1, "rope": 1, "wood": 1}          # sharp, fibrous+sturdy, sturdy
    assert w.validate(p, Action("craft", {"item": "spear"})) is None
    err, events = solo(w, pid, Action("craft", {"item": "spear"}))
    assert err is None and p.count("spear") == 1 and sum(p.inventory.values()) == 1
    used = next(e for e in events if e["kind"] == "crafted")["data"]["used"]
    assert sum(used.values()) == 3


def test_catalog_shows_needs_with_a_concrete_suggestion():
    w = world()
    pid, p = person(w)
    p.known_recipes.add("raft")
    view = w.observe(pid)["catalog"]["recipes"]["raft"]
    assert view["needs"] == {"buoyant": 3, "fibrous": 1} and sum(view["cost"].values()) == 4
    assert "sharp" in w.observe(pid)["catalog"]["properties"]["flint"]


def test_inventing_a_raft_from_the_right_materials():
    w = world()
    pid, p = person(w)
    p.inventory = {"wood": 3, "fiber": 1}
    assert "raft" not in w.observe(pid)["catalog"]["recipes"]            # hidden until invented
    err, events = solo(w, pid, Action("invent", {"materials": {"wood": 3, "fiber": 1}, "name": "float-log"}))
    ev = next(e for e in events if e["kind"] == "invented")
    assert err is None and ev["data"]["recipe"] == "raft" and ev["data"]["called"] == "float-log"
    assert "raft" in p.known_recipes and p.count("raft") == 1 and p.count("wood") == 0
    assert w.inventions["raft"]["by"] == pid


def test_a_near_miss_gives_a_hint_and_costs_nothing():
    w = world()
    pid, p = person(w)
    p.inventory = {"wood": 3}
    err, events = solo(w, pid, Action("invent", {"materials": {"wood": 3}}))
    ev = next(e for e in events if e["kind"] == "invention_failed")
    assert "fibrous" in ev["data"]["hint"] and p.count("wood") == 3
    m = Mind(person_id=pid, backend=None)
    m.perceive(w.observe(pid))
    assert "fibrous" in m.invention_hints and ("wood",) in m.tried_inventions


def test_invented_recipes_can_be_taught():
    w = world()
    a, b = sorted(w.people)[:2]
    w.people[b].pos = w.people[a].pos
    w.people[a].known_recipes.add("raft")
    solo(w, a, Action("talk", {"to": b, "topic": "raft"}))
    assert "raft" in w.people[b].known_recipes


def test_rafts_cross_water_and_minds_route_over_it():
    w = world()
    pid, p = person(w)
    water = next(pos for pos, t in w.tiles.items() if t.terrain == "ocean"
                 and any(w.walkable(q) for q in w.neighbors(pos)))
    p.pos = next(q for q in w.neighbors(water) if w.walkable(q))
    d = next(d for d in w.grid.dirs if w.grid.step(p.pos, d) == water)
    assert "cannot walk onto ocean" in w.validate(p, Action("move", {"dir": d}))
    p.inventory = {"raft": 1}
    assert w.validate(p, Action("move", {"dir": d})) is None
    assert w.observe(pid)["self"]["can_cross"] == ["ocean", "river"]
    m = Mind(person_id=pid, backend=PlannerBackend(seed=1, client=Scripted()))
    m.perceive(w.observe(pid))
    step = m.backend._step_toward(w.observe(pid), m, water, "sail")
    assert step is not None and step.params["dir"] == d


def test_drop_leaves_materials_but_not_your_raft_at_sea():
    w = world()
    pid, p = person(w)
    p.inventory = {"wood": 4}
    err, _ = solo(w, pid, Action("drop", {"items": {"wood": 3}}))
    assert err is None and p.count("wood") == 1 and w.tiles[p.pos].resources["wood"] >= 3
    p.inventory = {"raft": 1}
    p.pos = next(pos for pos, t in w.tiles.items() if t.terrain == "ocean")
    assert "sink" in w.validate(p, Action("drop", {"items": {"raft": 1}}))


def test_buildings_keep_their_spacing_and_minds_accept_it():
    w = world()
    pid, p = person(w)
    fire = next(b for b in w.buildings.values() if b.type == "fire")
    p.pos = next(q for q in w.neighbors(fire.pos) if w.tiles[q].terrain in ("grass", "beach", "scrub")
                 and w.tiles[q].building_id is None)
    p.known_recipes.add("fire")
    p.inventory = {"wood": 3, "stone": 1}
    assert "within 2 tiles" in w.validate(p, Action("build", {"type": "fire"}))
    m = Mind(person_id=pid, backend=None)
    solo(w, pid, Action("build", {"type": "fire"}))
    m.perceive(w.observe(pid))
    assert "fire" in m.made


def test_a_spear_lets_you_fish_without_a_rod():
    w = world()
    pid, p = person(w)
    p.pos = next(pos for pos, t in w.tiles.items() if w.walkable(pos)
                 and any(w.tiles[q].resources.get("fish", 0) > 0 for q in w.neighbors(pos)))
    assert "fishing_rod" in w.validate(p, Action("gather", {"resource": "fish"}))
    p.inventory = {"spear": 1}
    assert w.validate(p, Action("gather", {"resource": "fish"})) is None


def test_rule_minds_with_nothing_to_make_experiment():
    w = world()
    pid, p = person(w)
    p.known_recipes = set()
    p.inventory = {"wood": 3, "fiber": 1}
    m = Mind(person_id=pid, backend=RuleBackend(3))
    m.drives.values.update({"ambition": 0.95, "curiosity": 0.0, "social": 0.0, "kin": 0.0})
    acts = []
    for _ in range(40):
        a = m.backend._ambition(w.observe(pid), m)
        if a:
            acts.append(a)
    assert any(a.type == "invent" for a in acts)


def test_planner_invent_and_drop_steps():
    w = world()
    pid, p = person(w)
    p.inventory = {"reeds": 4, "fiber": 2}
    be = PlannerBackend(seed=1, client=Scripted(plan({"do": "invent", "materials": "3 reeds, 1 fiber", "name": "reed boat"},
                                                     {"do": "drop", "items": "1 fiber"})))
    be.journaling = False
    m = Mind(person_id=pid, backend=be)
    a = m.decide(w.observe(pid))
    assert a.type == "invent" and a.params == {"materials": {"reeds": 3, "fiber": 1}, "name": "reed boat"}
    solo(w, pid, a)
    assert "raft" in p.known_recipes


def test_children_pick_up_recipes_from_parents_nearby():
    w = world()
    a, b = sorted(w.people)[:2]
    w.people[b].parents = (a,)
    w.people[b].known_recipes = set()
    w.people[b].pos = w.people[a].pos
    w.people[a].known_recipes = {"hut", "raft"}
    w.life = type(w.life)(**{**w.life.__dict__, "apprentice_rate": 1.0})
    from civsim.world import lifecycle
    lifecycle.tick(w)
    assert len(w.people[b].known_recipes & {"hut", "raft"}) == 1


def test_islands_hold_things_found_nowhere_else():
    w = world()
    isles = [t for t in w.tiles.values() if t.terrain == "island grove"]
    assert isles and all(t.resources.get("obsidian") for t in isles)
    assert not any(t.resources.get("obsidian") for t in w.tiles.values() if t.terrain != "island grove")
    assert "sharp" in w.resource_types["obsidian"].properties
