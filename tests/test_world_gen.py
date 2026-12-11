"""M9: generated worlds with elevation, biomes, rivers and islands; materials; seasonal and poisonous plants."""
from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.sim.runner import build_minds, run
from civsim.world import gen
from civsim.world.world import World


def frontier(seed=7, **kw):
    return gen.generate(seed=seed, width=kw.pop("width", 24), height=kw.pop("height", 18), founders=6, **kw)


def test_founders_form_a_band_with_a_camp():
    spec = gen.generate(seed=3, width=32, height=24)
    w = World(spec)
    assert {b.type for b in w.buildings.values()} == {"hut", "fire"}
    a = Mind(person_id="p0", backend=None)
    a.perceive(w.observe("p0"))
    assert a.relations.get("p1").trust == 0.75


def test_generated_world_is_playable_and_varied():
    for seed in (1, 2, 3, 7):
        spec = frontier(seed)
        w = World(spec)
        names = {t.terrain for t in w.tiles.values()}
        assert {"ocean", "grass", "forest", "hills"} <= names
        assert all(w.walkable(p.pos) for p in w.people.values())
        assert all(t.elevation is not None for t in w.tiles.values())
        assert all(t.elevation == 0 for t in w.tiles.values() if t.terrain == "ocean")
        assert max(t.elevation for t in w.tiles.values()) >= 7


def test_generation_is_reproducible_from_a_seed():
    assert frontier(5) == frontier(5) and frontier(5)["map"] != frontier(6)["map"]


def test_materials_have_properties_and_observations_show_elevation():
    w = World(frontier())
    assert "sharp" in w.resource_types["flint"].properties and "buoyant" in w.resource_types["reeds"].properties
    obs = w.observe(next(iter(w.people)))
    assert "elevation" in obs["visible_tiles"][0]


def test_poison_sickens_and_minds_learn_from_it_including_onlookers():
    w = World(frontier())
    a, b = sorted(w.people)[:2]
    w.people[b].pos = w.people[a].pos
    w.people[a].inventory = {"pale_caps": 1}
    w.people[a].satiety = 5
    ma, mb = Mind(person_id=a, backend=None), Mind(person_id=b, backend=None)
    health = w.people[a].health
    for pid in w.living_ids():
        w.submit(pid, Action("eat", {"item": "pale_caps"}) if pid == a else Action("wait"))
    events = w.resolve_turn()
    assert w.people[a].health == health - 2 and any(e["kind"] == "sickened" for e in events)
    ma.perceive(w.observe(a))
    mb.perceive(w.observe(b))
    assert "pale_caps" in ma.bad_foods and "pale_caps" in mb.bad_foods
    assert any("fell sick" in m.text for m in ma.memory.recent)


def test_poison_can_kill():
    w = World(frontier())
    a = sorted(w.people)[0]
    w.people[a].inventory, w.people[a].health, w.people[a].satiety = {"pale_caps": 1}, 1, 3
    for pid in w.living_ids():
        w.submit(pid, Action("eat", {"item": "pale_caps"}) if pid == a else Action("wait"))
    events = w.resolve_turn()
    assert not w.people[a].alive and any(e["kind"] == "died" and e["data"]["cause"] == "poison" for e in events)


def test_rule_minds_avoid_food_that_sickened_them():
    from civsim.mind.backends.rule_bot import RuleBackend
    w = World(frontier())
    a = sorted(w.people)[0]
    w.people[a].inventory, w.people[a].satiety = {"pale_caps": 2, "roots": 1}, 2
    m = Mind(person_id=a, backend=RuleBackend(1))
    m.bad_foods.add("pale_caps")
    act = m.decide(w.observe(a))
    assert act.type == "eat" and act.params["item"] == "roots"


def test_plants_grow_only_in_their_seasons():
    from civsim.world import ecology
    spec = frontier()
    spec["seasons"] = {"days_per_season": 1, "amplitude": 0.0}
    spec["ecology"] = {"mushrooms": {"growth": 1.0, "spread": 0.0, "seasons": ["autumn"]}}
    w = World(spec)
    tile = next(t for t in w.tiles.values() if t.max_resources.get("mushrooms"))
    tile.resources["mushrooms"] = 0
    tile.max_resources["mushrooms"] = 5
    tile.resources["mushrooms"] = 1
    for turn in range(w.day_length * 2):                  # spring and summer: nothing
        w.turn = turn
        ecology.tick(w, turn + 1)
    assert tile.resources["mushrooms"] == 1
    w.turn = w.day_length * 2                             # autumn
    ecology.tick(w, w.turn + 1)
    assert tile.resources["mushrooms"] == 2


def test_a_society_lasts_on_a_generated_world():
    w = World(gen.generate(seed=7, width=32, height=24))       # the default frontier seed
    minds = build_minds(w, "rule")
    run(w, minds, 800)
    assert len(w.living_ids()) >= 8 and any(e for e in w.people.values() if e.generation > 0)


def test_days_can_be_longer_and_the_realms_have_twenty_turn_days():
    from pathlib import Path
    import json
    generate = gen.generate
    assert generate(seed=4)["day_length"] == 10                                   # old worlds unchanged
    spec = generate(seed=4, day_length=20)
    assert spec["day_length"] == 20 and {k: v for k, v in spec.items() if k not in ("day_length", "life")} == \
        {k: v for k, v in generate(seed=4).items() if k not in ("day_length", "life")}   # nothing else moves
    assert spec["life"]["in_days"] and spec["life"]["lifespan"] == 90                   # L4: lives keep their length
    realms = json.loads((Path(__file__).resolve().parents[1] / "worlds" / "realms.json").read_text())
    assert realms["day_length"] == 20


def test_hash_check_script_is_in_the_repo():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "scripts" / "hashcheck.py").read_text()
    assert "BASELINE = {" in src and "eb4c7b0b283a7299" in src
