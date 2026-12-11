"""L4 of docs/longrun-plan.md: minds and lives that stay sane over a long run."""
from civsim.mind.mind import Mind
from civsim.sim.runner import Minds, RetiredUsage
from civsim.world.lifecycle import LifeRules


def test_a_minds_map_forgets_far_places_past_its_cap():
    m = Mind(person_id="p0", backend=None)
    for i in range(50):
        p = (i, 0)
        m.seen[p] = {"pos": list(p), "building": {"type": "hut"} if i == 3 else None}
        m.seen_at[p] = i
        m.visited.add(p)
    assert m.forget_far(cap=20) == 32                   # down to 90% of the cap
    assert len(m.seen) == 18 and (3, 0) in m.seen         # the oldest go, the hut stays
    assert (49, 0) in m.seen and (5, 0) not in m.seen and m.visited <= m.seen.keys()
    assert m.forget_far(cap=100) == 0                     # under the cap: untouched


def test_dead_minds_leave_only_their_usage():
    class Be:
        def __init__(self, n):
            self.stats = {"calls": n, "fallbacks": 1, "small_calls": 0}
            self.client = self.small_client = None
    minds = Minds(factory=None)
    minds.retired = [Be(5)]                               # as an older checkpoint left it
    total = RetiredUsage(); total.add(Be(3))
    minds.retired = [Be(5), total]
    import civsim.sim.runner as R
    keep = R._is_llm
    R._is_llm = lambda be: isinstance(be, Be)
    try:
        class M:
            backend = Be(7)
        minds["p1"] = M()
        minds.retire("p1")
    finally:
        R._is_llm = keep
    assert len(minds.retired) == 1 and isinstance(minds.retired[0], RetiredUsage)
    assert minds.retired[0].stats["calls"] == 15 and minds.retired[0].stats["fallbacks"] == 3


def test_lives_in_days():
    L = LifeRules.from_spec({"lifespan": 90, "adult_age": 10, "cooldown": 6, "in_days": True}, day_length=20)
    assert (L.lifespan, L.adult_age, L.cooldown) == (1800, 200, 120)
    assert LifeRules.from_spec({"lifespan": 900}).lifespan == 900                     # turns, as before


def test_a_planner_in_a_rut_is_nudged():
    from civsim.mind.backends.planner_bot import in_a_rut
    assert in_a_rut(["Gather berries.", "gather berries", "Rest.", "Gather berries!", "gather berries"]) == ("gather berries", 4)
    assert in_a_rut(["a", "b", "a", "c", "a"]) is None


def test_the_dead_leave_no_bookkeeping_and_old_offers_go():
    import json
    from civsim.protocol.trade import TradeOffer as Offer
    from civsim.world.gen import generate
    from civsim.world.world import World
    spec = json.loads(json.dumps(generate(seed=3, width=24, height=18, founders=4, longrun=True)))
    spec["history"]["offers"] = 2
    w = World(spec, seed=1)
    a = sorted(w.people)[0]
    w.experience[a]["gathered"] += 3
    w.kill(a, "test")
    for i in range(5):
        w.offers[f"o{i}"] = Offer(id=f"o{i}", from_id=a, to_id=a, give={}, want={}, created_turn=i, expires_turn=i + 1,
                                  status="accepted")
    w.turn = w.day_length + 1
    w._forget_old(w.turn + 1)
    assert a not in w.experience and a not in w.last_events and a in w.people   # the person stays
    assert sorted(w.offers) == ["o3", "o4"]
    assert "history" not in generate(seed=3, width=24, height=18, founders=4)


def test_little_known_old_art_fades_and_ids_are_never_reused():
    from types import SimpleNamespace
    from civsim.world import art
    w = SimpleNamespace(turn=0, day_length=10, events=[])
    w.emit = lambda kind, actor, data, *rest: w.events.append(kind)
    w.__dict__["artworks"] = {"a:1": {"id": "a:1", "pos": [1, 1], "turn": 0, "seen_by": ["x"], "by": "p", "title": "Old"},
                              "a:2": {"id": "a:2", "pos": [2, 2], "turn": 0, "seen_by": list("abcdefg"), "by": "p", "title": "Famous"},
                              "a:3": {"id": "a:3", "pos": None, "turn": 0, "seen_by": [], "by": "p", "title": "Song"}}
    w.turn = 130 * 10
    assert art.fade(w, 120) == 1 and sorted(art.works(w)) == ["a:2", "a:3"] and w.events == ["art_faded"]


def test_untended_buildings_fall_to_ruin():
    import json
    from civsim.world.building import Building
    from civsim.world.gen import generate
    from civsim.world.world import World
    spec = json.loads(json.dumps(generate(seed=3, width=40, height=30, founders=3, longrun=True, fire=True, build=True)))
    spec["history"]["ruin_days"] = 1
    w = World(spec, seed=1)
    people = [w.people[p].pos for p in w.living_ids()]
    far = next(p for p in sorted(w.tiles) if w.walkable(p) and all(w.distance(p, q) > 6 for q in people)
               and w.tiles[p].building_id is None)
    near = w.people[sorted(w.people)[0]].pos
    for pos, bid in ((far, "b900"), (near, "b901")):
        w.buildings[bid] = Building(id=bid, type="hut", owner_id=None, pos=pos, built_turn=0)
        w.tiles[pos].building_id = bid
    w.turn = 3 * w.day_length
    w._decay(1)
    assert "b900" not in w.buildings and "b901" in w.buildings
    assert any(e.kind == "fell_to_ruin" for e in w._events)


def test_townsfolk_journal_weekly_and_protagonists_nightly():
    # L9: 72 nightly reflections were a backlog the model never cleared
    from civsim.mind.backends.planner_bot import PlannerBackend, UNVOICED_JOURNAL_DAYS
    asked = []

    class Fake:
        journaling, voiced, _journal_future, _journal_day, pool, stats = True, False, None, 0, None, {"journal_errors": 0}
        _journal_client = lambda self: type("C", (), {"complete_json": lambda *a, **k: asked.append(1) or {}})()
        _install_journal = lambda self, *a: None

    class M:
        person_id = ""
        class memory:
            days = 0
    import civsim.mind.backends.planner_bot as pb
    keep = pb.build_journal_prompt
    pb.build_journal_prompt = lambda obs, mind: "p"
    try:
        f = Fake()
        for day in range(1, 15):
            M.memory.days = day
            PlannerBackend._journal(f, {}, M)
        assert len(asked) == 14 // UNVOICED_JOURNAL_DAYS
        f.voiced, f._journal_day, asked[:] = True, 0, []
        for day in range(1, 8):
            M.memory.days = day
            PlannerBackend._journal(f, {}, M)
        assert len(asked) == 7
    finally:
        pb.build_journal_prompt = keep


def test_townsfolk_journal_on_different_nights():
    from civsim.mind.backends.planner_bot import UNVOICED_JOURNAL_DAYS
    nights = {sum(map(ord, f"c{n}")) % UNVOICED_JOURNAL_DAYS for n in range(100, 140)}
    assert len(nights) == UNVOICED_JOURNAL_DAYS                       # spread over the week


def test_space_is_never_negative():
    # a soak crashed when an heir over capacity was handed "min(n, space())" of something
    from civsim.body.person import Person
    p = Person(id="p", name="P", pos=(0, 0))
    p.inventory = {"wood": p.capacity + 5}
    assert p.space() == 0
