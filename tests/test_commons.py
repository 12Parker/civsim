"""B2 of docs/research-ideas.md: commons that can collapse, and limits on them by custom (after GovSim)."""
from civsim.mind.backends.planner_bot import PlannerBackend
from civsim.mind.backends.rule_bot import RuleBackend
from civsim.mind.llm.plan_prompt import UNIVERSALIZE, build_plan_prompt
from civsim.mind.mind import Mind
from civsim.protocol.actions import Action
from civsim.world import commons, society
from civsim.world.world import World
from tests.conftest import generated


def _world():
    w = World.from_file(generated("commons", width=40, height=30, founders=6, geo=True, fire=True, build=True,
                                  society=True, commons=True), seed=1)
    c = commons.state(w)["list"][0]
    return w, c


def _set_stock(w, c, n):
    res = c["resource"]
    left = n
    for p in c["tiles"]:
        t = w.tiles[tuple(p)]
        t.resources[res] = min(t.max_resources[res], left)
        left -= t.resources[res]


def _dawn(w):
    w.turn = (w.turn // w.day_length + 1) * w.day_length
    w._events.clear()
    commons.tick(w)


def test_commons_are_found_and_grow_as_a_whole_at_dawn():
    w, c = _world()
    assert w.spec["commons"]["resources"] and c["cap"] > 0 and len(c["tiles"]) >= commons.MIN_TILES
    assert (tuple(c["tiles"][0]), c["resource"]) in commons.tiles(w)
    _set_stock(w, c, c["cap"] // 2)
    s = commons.stock(w, c)
    _dawn(w)
    grow = round(w.spec["commons"]["growth"] * s * (1 - s / c["cap"]))
    assert commons.stock(w, c) == s + grow
    w2, c2 = _world()                                       # no random draws: the same again
    _set_stock(w2, c2, c2["cap"] // 2)
    _dawn(w2)
    assert commons.stock(w2, c2) == commons.stock(w, c)


def test_taken_too_low_it_fails_and_taken_to_nothing_it_collapses():
    w, c = _world()
    _set_stock(w, c, int(c["cap"] * 0.1))
    _dawn(w)
    assert any(e.kind == "commons_failing" for e in w._events) and commons.health(w, c) == "failing"
    _set_stock(w, c, 0)
    _dawn(w)
    assert any(e.kind == "commons_collapsed" for e in w._events) and commons.health(w, c) == "collapsed"
    for _ in range(commons.RECOVER_DAYS):
        _dawn(w)
    assert 0 < commons.stock(w, c) < 0.2 * c["cap"]


def _adopt_limit(w, c, per_day):
    st = society.state(w)
    b = society.band(w, sorted(w.living_ids())[0])
    st["customs"].setdefault(b, []).append({"id": "c:x", "text": "go easy", "by": "p0", "day": 0, "supporters": 3,
                                            "limit": {"resource": c["resource"], "per_day": per_day}})


def test_a_limit_by_custom_is_shown_and_breaking_it_in_sight_costs_standing():
    w, c = _world()
    a, b = (w.people[x] for x in sorted(w.living_ids())[:2])
    a.pos = b.pos = tuple(c["tiles"][0])
    assert w.validate(a, Action("propose_custom", {"text": "t", "limit": {"resource": "nope", "per_day": 2}})) \
        .startswith("a limit is")
    assert w.validate(a, Action("propose_custom", {"text": "t", "limit": {"resource": c["resource"], "per_day": 2}})) is None
    _adopt_limit(w, c, 2)
    view = next(x for x in w.observe(a.id)["self"]["commons"] if x["id"] == c["id"])
    assert view["limit"] == 2 and view["took_today"] == 0 and "spare" not in view
    w._events.clear()
    w.emit("gathered", a.id, {"resource": c["resource"], "amount": 3, "tile": list(a.pos)})
    commons.tick(w)
    broken = [e for e in w._events if e.kind == "limit_broken"]
    assert broken and broken[0].data["seen"] and b.id in broken[0].involves
    assert "spare" in next(x for x in w.observe(a.id)["self"]["commons"] if x["id"] == c["id"])
    assert society.DEEDS["limit_broken"] < 0


def test_rule_bots_ask_for_a_limit_on_a_thinning_commons_and_keep_to_it():
    w, c = _world()
    a = w.people[sorted(w.living_ids())[0]]
    a.pos = tuple(c["tiles"][0])
    _set_stock(w, c, int(c["cap"] * 0.5))
    bot = RuleBackend(1)
    mind = Mind(person_id=a.id, backend=bot, traits=a.traits)
    act = bot._commons_limit(w.observe(a.id), mind)
    assert act.type == "propose_custom" and act.params["limit"]["resource"] == c["resource"]
    assert w.validate(a, act) is None
    _adopt_limit(w, c, 1)
    commons.state(w)["taken"][f'{c["id"]}:{a.id}'] = 1
    obs = w.observe(a.id)
    mind.perceive(obs)
    act = bot.decide(obs, mind)
    assert not (act.type == "gather" and act.params.get("resource") == c["resource"]
                and tuple(obs["self"]["pos"]) in mind.spare.get(c["resource"], ()))


def test_the_planner_sees_the_commons_and_can_propose_a_limit():
    w, c = _world()
    a = w.people[sorted(w.living_ids())[0]]
    a.pos = tuple(c["tiles"][0])
    be = PlannerBackend(seed=1, client=None)
    mind = Mind(person_id=a.id, backend=be, traits=a.traits)
    obs = w.observe(a.id)
    prompt = build_plan_prompt(obs, mind)
    assert c["name"] in prompt and "grows back about" in prompt and UNIVERSALIZE not in prompt
    w.spec["commons"]["universalize"] = True
    assert UNIVERSALIZE in build_plan_prompt(w.observe(a.id), mind)
    kind, act = be._do_propose_custom({"do": "propose_custom", "text": "go easy", "resource": c["resource"],
                                       "per_day": 3}, obs, mind, {})
    assert act.params["limit"] == {"resource": c["resource"], "per_day": 3}
