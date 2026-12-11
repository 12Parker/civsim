"""L5 of docs/longrun-plan.md: inheritance, standing and leaders, customs."""
import json

import pytest

from civsim.protocol.actions import ACTIONS, Action
from civsim.sim.runner import build_minds, run
from civsim.world import society
from civsim.world.gen import generate
from civsim.world.world import World


@pytest.fixture(scope="module")
def spec():
    return json.loads(json.dumps(generate(seed=3, width=32, height=24, founders=8, bands=2, society=True)))


def fresh(spec):
    return World(json.loads(json.dumps(spec)), seed=1)


def act(w, pid, action):
    for q in w.living_ids():
        err = w.submit(q, action if q == pid else Action("wait"))
        if q == pid:
            assert err is None, err
    return w.resolve_turn()


def test_off_by_default_and_on_with_the_flag(spec):
    assert spec["society"]["customs"] and "society" not in generate(seed=7)


def test_the_dead_leave_their_things_to_their_children(spec):
    w = fresh(spec)
    a, b = sorted(w.people)[:2]
    w.people[b].parents = (a,)
    w.people[a].inventory = {"wood": 3, "flint": 1}
    w.people[b].inventory = {}
    w.kill(a, "test")
    assert w.people[a].inventory == {} and w.people[b].inventory == {"flint": 1, "wood": 3}
    assert any(e.kind == "inherited" for e in w._events)


def test_deeds_make_a_leader_and_customs_are_adopted_with_support(spec):
    w = fresh(spec)
    band0 = sorted(p for p in w.living_ids() if society.band(w, p) == 0)
    st = society.state(w)
    st["standing"][band0[1]] = 5.0
    w.turn = w.day_length * 3                          # this turn is dawn
    act(w, band0[0], Action("wait"))
    assert society.leader(w, band0[0]) == band0[1]
    assert ACTIONS["propose_custom"].validate(w, w.people[band0[0]], {"text": ""}) is not None
    act(w, band0[0], Action("propose_custom", {"text": "Share food with the hungry."}))
    cid = next(iter(st["proposals"]))
    need = society.needed(w, 0)
    act(w, band0[1], Action("support_custom", {"custom": cid}))   # the leader's support counts twice
    if need > 3:
        for q in band0[2:need - 1]:
            act(w, q, Action("support_custom", {"custom": cid}))
    assert st["customs"].get(0) and st["customs"][0][0]["text"] == "Share food with the hungry."
    other = next(p for p in w.living_ids() if society.band(w, p) == 1)
    assert "Share food with the hungry." not in w.observe(other)["self"]["society"]["customs"]
    assert w.observe(band0[0])["self"]["society"]["customs"] == ["Share food with the hungry."]


def test_rule_bots_choose_leaders_and_keep_customs(spec):
    w = fresh(spec)
    kinds = {}

    class L:
        light_every = 0

        def turn(self, turn, obs, actions, events, h, minds=None, snapshot=None):
            for e in events:
                kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    run(w, build_minds(w, "rule"), 1500, L())
    assert kinds.get("leader_changed", 0) >= 2, kinds.get("leader_changed")
    assert kinds.get("custom_proposed", 0) >= 1 and kinds.get("custom_adopted", 0) >= 1, (kinds.get("custom_proposed"), kinds.get("custom_adopted"))
    assert "society" in w.snapshot()


def test_gifts_across_the_line_make_allies_and_crowding_makes_feuds(spec):
    w = fresh(spec)
    st = society.state(w)
    a = next(p for p in w.living_ids() if society.band(w, p) == 0)
    b = next(p for p in w.living_ids() if society.band(w, p) == 1)
    st["leaders"][1] = b
    w.turn = 1                                          # not dawn: no daily drift yet
    from civsim.protocol.events import Event
    for _ in range(4):                                  # gifts to their leader count three times
        society.tick(w, [Event(w.turn, "gave", a, {"to": b, "items": {"wood": 1}}, [b])])
    assert st["ties"]["0-1"]["score"] == 24.0
    w.turn = w.day_length * 5
    society.tick(w, [])
    assert st["ties"]["0-1"]["stance"] == "allies" and w.observe(a)["self"]["society"]["peoples"][1]["stance"] == "allies"
    from civsim.world import works
    works.settlements(w).update({"s1": {"band": 0, "pos": [5, 5]}, "s2": {"band": 1, "pos": [8, 5]}})
    st["ties"]["0-1"]["score"] = -16.0
    w.turn += w.day_length
    society.tick(w, [])
    assert st["ties"]["0-1"]["stance"] == "feud"
    assert any(e.kind == "feud_began" for e in w._events)


def test_viewers_get_the_society():
    from civsim.sim.log import compact_state
    from civsim.sim.replay import SLOW_LAYERS, VIEWER_3D
    assert "society" in SLOW_LAYERS and "society" in compact_state({"tiles": [], "people": [], "buildings": [], "society": {}}, {})
    assert "function peoplesSection(f, name)" in VIEWER_3D.read_text()


def test_trades_teach_the_world_what_things_are_worth(spec):
    w = fresh(spec)
    st = society.state(w)
    for _ in range(40):                                 # 1 wood fetches 3 berries, again and again
        society._learn_worth(st, {"wood": 1}, {"berries": 3})
        society._learn_worth(st, {"berries": 2}, {"fiber": 1})
        society._learn_worth(st, {"berries": 3}, {"wood": 1})
    wv = society.worth(w)
    assert wv["in"] == "berries" and 2.6 < wv["values"]["wood"] < 3.4 and 1.7 < wv["values"]["fiber"] < 2.3
    me = sorted(w.living_ids())[0]
    assert w.observe(me)["self"]["society"]["worth"]["in"] == "berries"


def test_a_visit_to_another_people_brings_news_and_ties(spec):
    from civsim.world import works
    w = fresh(spec)
    st = society.state(w)
    a = next(p for p in w.living_ids() if society.band(w, p) == 0)
    st["customs"][0] = [{"id": "c:1", "text": "Mend what you break.", "by": a, "day": 0, "supporters": 3}]
    works.settlements(w)["s9"] = {"name": "Far Hold", "band": 1, "pos": list(w.people[a].pos)}
    w.turn = w.day_length * 4
    society.tick(w, [])
    assert st["ties"]["0-1"]["score"] > 0 and any(e.kind == "visited" for e in w._events)
    host = next(p for p in w.living_ids() if society.band(w, p) == 1)
    assert list(w.observe(host)["self"]["society"]["news"].values()) == [["Mend what you break."]]
    n = sum(1 for e in w._events if e.kind == "visited")
    w.turn += w.day_length
    society.tick(w, [])
    assert sum(1 for e in w._events if e.kind == "visited") == n          # not again within 5 days


def test_a_traveller_trades_with_the_hosts():
    # L7: arrived among another people, a rule bot offers its spare goods for what the hosts carry
    from civsim.world import landmarks
    s = json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, bands=2, geo=True, peoples=True,
                                       society=True)))
    w = World(s, seed=1)
    minds = build_minds(w, "rule")
    a = next(p for p in w.living_ids() if landmarks.band(w, p) == 0)
    b = next(p for p in w.living_ids() if landmarks.band(w, p) == 1)
    w.people[b].pos = w.people[a].pos
    w.people[a].inventory = {"wood": 6}
    w.people[b].inventory = {"flint": 3}
    m = minds[a]
    m.__dict__["visiting"] = (w.people[a].pos, w.turn)
    obs = w.observe(a)
    assert any(p.get("band") == 1 for p in obs["people_nearby"])
    act = m.backend._visit(obs, m)
    assert act is not None and act.type == "offer_trade" and act.params["want"] == {"flint": 1}


def _peoples_world():
    s = json.loads(json.dumps(generate(seed=3, width=48, height=36, founders=4, bands=2, geo=True, peoples=True,
                                       society=True, fire=True, build=True, arcana=True, magic=True, ages=True)))
    return World(s, seed=1)


def test_coming_ashore_far_from_home_is_a_landfall():
    w = _peoples_world()
    pid = sorted(w.living_ids())[0]
    p = w.people[pid]
    water = next(q for q in sorted(w.tiles) if not w.walkable(q) and w.terrain_at(q).name in ("ocean", "open sea"))
    land = next(q for q in sorted(w.tiles) if w.walkable(q) and w.distance(q, p.pos) > 30)
    from civsim.world import works
    works.settlements(w)["home"] = {"name": "Home", "band": society.band(w, pid), "pos": list(p.pos)}
    w.turn = 1
    p.pos = water
    for _ in range(society.SEA_TURNS):
        society.tick(w, [])
    p.pos = land
    society.tick(w, [])
    assert any(e.kind == "landfall" and e.actor == pid for e in w._events)
    from civsim.sim.chronicle import Chronicle
    assert "made landfall" in Chronicle().describe(w, {"kind": "landfall", "actor": pid, "data": {"band": 0, "turns_at_sea": 9}})


def test_a_rule_bot_with_a_boat_sets_out_to_sea(monkeypatch):
    import civsim.mind.backends.rule_bot as rb
    monkeypatch.setattr(rb, "VOYAGE", 1.0)
    w = _peoples_world()
    minds = build_minds(w, "rule")
    pid = sorted(w.living_ids())[0]
    p = w.people[pid]
    def open_water(q, d):
        r = q
        for _ in range(6):
            r = w.grid.step(r, d)
            if not w.in_bounds(r) or w.terrain_at(r).name not in ("ocean", "open sea"):
                return False
        return True
    coast = next((q, d) for q in sorted(w.tiles) if w.walkable(q) for d in w.grid.dirs if open_water(q, d))
    p.pos = coast[0]
    p.add("boat", 1)
    p.energy = 10
    m = minds[pid]
    m.drives.values["curiosity"] = 1.0
    p.known_recipes.add("hut")
    obs = w.observe(pid)
    m.perceive(obs)
    m.backend._voyage(obs, m)                            # a settler packs what a hut takes first
    assert "packing" in m.__dict__ and "voyage" not in m.__dict__
    for k, n in w.recipes["hut"].cost.items():
        p.add(k, n)
    inland = next(q for q in w.grid.neighbors(coast[0]) if w.walkable(q))
    p.pos = inland                                       # packed, but away from the coast I chose
    obs = w.observe(pid)
    m.perceive(obs)
    back = m.backend._voyage(obs, m)
    assert back is not None and back.reason.startswith("heading back") and "voyage" not in m.__dict__
    p.pos = coast[0]
    obs = w.observe(pid)
    m.perceive(obs)
    act = m.backend._voyage(obs, m)
    assert act is not None and act.type == "move" and "voyage" in m.__dict__


def test_a_leader_keeps_the_place_until_clearly_passed():
    from civsim.world import society
    w = _peoples_world()
    st = society.state(w)
    a, b = sorted(q for q in w.living_ids() if society.band(w, q) == 0)[:2]
    st["standing"].update({a: 10.0, b: 5.0})
    w.turn = w.day_length * 3
    society._choose_leaders(w, st)
    assert st["leaders"][0] == a
    st["standing"][b] = 12.0                                  # ahead, but not clearly (needs 10 * 1.25 + 1)
    society._choose_leaders(w, st)
    assert st["leaders"][0] == a
    st["standing"][b] = 14.0
    society._choose_leaders(w, st)
    assert st["leaders"][0] == b
