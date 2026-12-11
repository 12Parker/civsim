"""Daughter villages from crowded homes, and unroofed walls that fall down."""
from civsim.mind.backends.planner_bot import PlannerBackend, _xy
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.llm.plan_prompt import VERBS, village_lines
from civsim.protocol.actions import ACTIONS, Action
from civsim.world import build, villages, works
from civsim.world.gen import generate
from civsim.world.world import World
from tests.conftest import generated


def _world(crowd=2):
    w = World.from_file(generated("villages", width=60, height=44, founders=6, geo=True, fire=True, build=True,
                                  society=True, villages=True), seed=1)
    w.spec["villages"]["crowd"] = crowd
    first = w.people[w.living_ids()[0]]
    if works.band_home(w, works.band_of(w, first.id)) is None:
        w.place_building("fire", first.pos, owner=first.id)
    villages.tick(w)
    return w


def check(w, p, action):
    return ACTIONS[action.type].validate(w, p, action.params)


def do(w, p, action):
    assert check(w, p, action) is None, check(w, p, action)
    ACTIONS[action.type].apply(w, p, action.params)


def test_the_generator_flag_and_old_worlds():
    spec = generate(seed=3, width=30, height=24, founders=3, geo=True, build=True, villages=True)
    assert spec["villages"]["crowd"] == 20 and spec["parts"]["decay_days"] == 10
    plain = generate(seed=3, width=30, height=24, founders=3, geo=True, build=True)
    assert "villages" not in plain and "decay_days" not in plain["parts"]
    w = World(plain, seed=1)
    assert "villages" not in w.observe(w.living_ids()[0])["self"]


def test_a_crowded_home_lists_sites_far_enough_away_with_food_and_wood():
    w = _world()
    p = w.people[w.living_ids()[0]]
    home = works.home(w, p.id)
    v = w.observe(p.id)["self"]["villages"]
    assert v["crowded"] and v["home_people"] == 6 and v["can_found"] and v["villages"] == []
    assert v["sites"], "a 60x44 land has somewhere to go"
    for s in v["sites"]:
        assert 10 <= w.distance(home, tuple(s["pos"])) <= 24 and villages.site_score(w, tuple(s["pos"])) > 0
    w.spec["villages"]["crowd"] = 7
    villages.tick(w)
    v = w.observe(p.id)["self"]["villages"]
    assert not v["crowded"] and "sites" not in v


def test_found_a_village_then_others_move_there_and_back():
    w = _world()
    a, b = (w.people[x] for x in w.living_ids()[:2])
    assert "crowded" not in (check(w, a, Action("found_village", {})) or "crowded")   # (not on a site yet)
    site = tuple(w.observe(a.id)["self"]["villages"]["sites"][0]["pos"])
    a.pos = site
    do(w, a, Action("found_village", {"name": "new  hope!"}))
    v = villages.state(w)["list"][0]
    assert v["name"] == "New Hope" and tuple(v["pos"]) == site and works.home(w, a.id) == site
    assert any(e.kind == "village_founded" and e.data["name"] == "New Hope" for e in w._events)
    assert "lately" in check(w, b, Action("found_village", {}))
    assert "go to New Hope first" in check(w, b, Action("move_to", {"village": "new hope"}))
    b.pos = site
    do(w, b, Action("move_to", {"village": "New Hope"}))
    assert works.home(w, b.id) == site
    assert "already" in check(w, b, Action("move_to", {"village": v["id"]}))
    villages.tick(w)
    seen = w.observe(b.id)["self"]["villages"]["villages"][0]
    assert seen["mine"] and seen["people"] == 2 and seen["family"] == 0
    do(w, b, Action("move_to", {"village": "home"}))
    assert works.home(w, b.id) == works.band_home(w, works.band_of(w, b.id))


def test_a_people_fills_its_villages_before_founding_another():
    w = _world()
    a = w.people[w.living_ids()[0]]
    sites = [tuple(s["pos"]) for s in w.observe(a.id)["self"]["villages"]["sites"]]
    a.pos = sites[0]
    do(w, a, Action("found_village", {}))
    w.turn += 9 * w.day_length
    w.spec["villages"]["crowd"] = 4
    villages.tick(w)
    c = w.people[w.living_ids()[1]]
    assert "has room yet" in check(w, c, Action("found_village", {}))


def test_a_village_is_a_settlement_of_its_own_once_it_has_buildings():
    w = _world()
    a = w.people[w.living_ids()[0]]
    site = tuple(w.observe(a.id)["self"]["villages"]["sites"][0]["pos"])
    a.pos = site
    do(w, a, Action("found_village", {"name": "Brook"}))
    home = works.band_home(w, works.band_of(w, a.id))
    placed = 0
    for centre in (home, site):
        for q in w.grid.within(centre, 3, w.width, w.height):
            t = w.terrain_at(q)
            if placed % 6 < 5 and t.walkable and t.buildable and not w.tiles[q].building_id:
                w.place_building("hut", q, owner=a.id)
                placed += 1
        placed = 0
    w.turn = (w.turn // 10 + 1) * 10
    works.tick(w)
    names = {s["name"] for s in works.settlements(w).values()}
    assert "Brook" in names and len(names) == 2


def test_a_child_born_in_a_village_lives_there():
    from civsim.world import lifecycle
    w = _world()
    a, b = (w.people[x] for x in w.living_ids()[:2])
    a.__dict__["home_at"] = [5, 5]
    child = lifecycle.birth(w, a, b)
    assert child.__dict__["home_at"] == [5, 5] and works.home(w, child.id) == (5, 5)


def test_unroofed_walls_fall_when_nobody_builds_near_them():
    w = _world()
    w.spec["parts"]["decay_days"] = 2
    p = w.people[w.living_ids()[0]]
    p.inventory.update({"wood_wall": 3, "wood_roof": 1})
    lone, house = None, None
    for q in sorted(w.grid.within(p.pos, 6, w.width, w.height)):
        t = w.terrain_at(q)
        if t.walkable and t.buildable and not w.tiles[q].building_id and w.in_bounds(q):
            if lone is None:
                lone = q
            elif w.distance(q, lone) >= 4:
                house = q
                break
    d = w.grid.dirs[0]
    for at in (lone, house):
        p.pos = at
        do(w, p, Action("place", {"part": "wood_wall", "slot": f"wall_{d}", "level": 0, "where": "here"}))
    p.pos = house
    do(w, p, Action("place", {"part": "wood_roof", "slot": "roof", "level": 0, "where": "here"}))
    w.turn = (w.turn // w.day_length + 1) * w.day_length
    assert build.decay(w) == []                              # placed lately: someone is at work here
    w.turn += 3 * w.day_length
    fallen = build.decay(w)
    assert [f.pos for f in fallen] == [build.canonical(w, lone, f"wall_{d}@0")[0]]
    assert any(e.kind == "collapsed" and e.data.get("why") == "left unroofed" for e in w._events)
    assert any(k[1].startswith("wall_") for k in w.placed)   # the roofed one stands


def test_rule_builders_finish_a_half_built_house_first():
    assert RuleBackend._half_built({"terrain": "grass", "parts": {"wall_e@0": "wood wall"}})
    assert not RuleBackend._half_built({"terrain": "grass", "parts": {"wall_e@0": "wood wall", "roof@0": "wood roof"}})
    assert not RuleBackend._half_built({"terrain": "grass", "building_id": "b1", "parts": {"wall_e@0": "x"}})
    assert not RuleBackend._half_built({"terrain": "grass", "parts": {}})


def test_rule_bots_found_and_follow_to_villages():
    from civsim.sim.runner import LLMOptions, build_minds
    w = _world()
    minds = build_minds(w, "rule", LLMOptions())
    pid = w.living_ids()[0]
    m = minds[pid]
    m.drives.values["ambition"] = 1.0
    import civsim.mind.backends.rule_bot as rb
    old = rb.VILLAGE_FOUND
    rb.VILLAGE_FOUND = 1.0
    m.backend._step_toward = lambda obs, mind, to, reason: Action("move", {"dir": "e"}, reason=reason)
    try:
        obs = w.observe(pid)
        assert m.backend._village(obs, m).type == "move"
    finally:
        rb.VILLAGE_FOUND = old
    errand = m.__dict__["village_errand"]
    assert errand["do"] == "found" and list(errand["to"]) in [s["pos"] for s in obs["self"]["villages"]["sites"]]
    w.people[pid].pos = tuple(errand["to"])
    act = m.backend._village(w.observe(pid), m)
    assert act.type == "found_village"


def test_planner_verbs_and_prompt():
    assert VERBS["found_village"] == ("name", "at") and VERBS["move_to"] == ("village",)
    assert _xy("12, 30") == (12, 30) and _xy([3, 4]) == (3, 4) and _xy("north") is None
    w = _world()
    pid = w.living_ids()[0]
    obs = w.observe(pid)
    text = "\n".join(village_lines(obs))
    assert "Home is crowded" in text and '"do": "found_village"' in text
    be = PlannerBackend(seed=1, client=None)
    be._step_toward = lambda obs, mind, to, reason: Action("move", {"dir": "e"}, reason=reason)
    from civsim.sim.runner import LLMOptions, build_minds
    m = build_minds(w, "rule", LLMOptions())[pid]
    st = {}
    out = PlannerBackend._do_found_village(be, {"do": "found_village"}, obs, m, st)
    assert out[0] == "act" and out[1].type == "move" and st["at"]
    w.people[pid].pos = tuple(st["at"])
    out = PlannerBackend._do_found_village(be, {"do": "found_village", "name": "Ford"}, w.observe(pid), m, st)
    assert out[1].type == "found_village" and out[1].params == {"name": "Ford"}
    assert PlannerBackend._do_found_village(be, {}, w.observe(pid), m, st) == ("done", None)
