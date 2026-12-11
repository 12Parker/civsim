"""Real days (docs/day-plan.md): the clock and rates per hour (C1-C2), activities that last (C3), sleep, energy and
meals (C4-C5), routines (C6)."""
import json

from civsim.protocol.actions import Action
from civsim.sim.runner import build_minds, step
from civsim.world import activities, body_clock, clock
from civsim.world.gen import generate
from civsim.world.world import World
from tests.conftest import generated

KW = dict(geo=True, fire=True, build=True, society=True, width=40, height=30, founders=4, bands=1, day=True)


def world(seed=1, **kw):
    return World.from_file(generated("day", **{**KW, **kw}), seed=seed)


def fresh(minutes=15, **kw):
    return World(json.loads(json.dumps(generate(seed=7, name="d", **{**KW, "minutes_per_turn": minutes, **kw}))), seed=1)


def someone(w):
    return w.people[sorted(w.living_ids())[0]]


class Waiter:
    """A mind that always waits (or does what it's told once)."""
    backend = None

    def __init__(self, first=None):
        self.first, self.asked = first, 0

    def decide(self, obs):
        self.asked += 1
        a, self.first = self.first, None
        return a or Action("wait")


def test_the_clock_tells_the_time():
    w = world()
    assert w.day_length == 96 and clock.minutes(w) == 15 and clock.legacy_every(w) == 4
    assert clock.time_of(w, 0) == (0, 6, 0) and clock.time_of(w, 4) == (0, 7, 0) and clock.time_of(w, 96 + 72) == (1, 0, 0)
    assert clock.part(6.5) == "dawn" and clock.part(12) == "noon" and clock.part(23) == "night" and clock.part(2) == "night"
    assert clock.turn_at(w, 1, 12) == 96 + 24 and clock.turns(w, 2) == 8
    assert w.observe(someone(w).id)["world"]["time"]["clock"] == "06:00"
    assert fresh(30).day_length == 48


def test_lives_and_ages_stay_in_days():
    plain = World(json.loads(json.dumps(generate(seed=7, name="p", **{**KW, "day": False}))), seed=1)
    w = world()
    assert w.life.lifespan / w.day_length == plain.life.lifespan / plain.day_length
    a = {p.id: -p.born_turn / w.day_length for p in w.people.values()}
    b = {p.id: -p.born_turn / plain.day_length for p in plain.people.values()}
    assert all(abs(a[k] - b[k]) < 0.05 for k in a)


def _hours(w, hours):
    minds = {pid: Waiter() for pid in w.living_ids()}
    for _ in range(clock.turns(w, hours)):
        step(w, minds)


def test_rates_are_per_hour_whatever_the_turn_length():
    """A 15-minute world and a 30-minute one agree, per hour, on hunger, fatigue and the land's regrowth."""
    out = []
    for m in (15, 30):
        w = fresh(m)
        for p in w.people.values():
            p.satiety, p.health = w.body.max_satiety, w.body.max_health
        for t in list(w.tiles.values())[:400]:
            for r in t.resources:
                t.resources[r] = 0
        _hours(w, 24)
        regrown = sum(sum(t.resources.values()) for t in list(w.tiles.values())[:400])
        out.append((sum(p.satiety for p in w.people.values()), sum(body_clock.energy_of(p) for p in w.people.values()),
                    regrown, w.turn))
    (s1, e1, g1, t1), (s2, e2, g2, t2) = out
    assert t1 == 2 * t2 == 96
    assert abs(s1 - s2) <= 1 and abs(e1 - e2) < 0.5
    assert g1 > 0 and abs(g1 - g2) <= 0.2 * max(g1, g2)


def test_old_worlds_have_no_clock_and_no_travel():
    from civsim.world.world import World as W
    w = W.from_file("civsim/world/base.json", seed=1)
    p = someone(w)
    assert "time" not in w.observe(p.id)["world"] and w.validate(p, Action("travel", {"to": [1, 1]}))
    assert w.validate(p, Action("sleep"))


def test_a_lasting_action_goes_on_without_the_mind():
    w = world()
    p = someone(w)
    res = next((r for r in ("berries", "wood", "stone") if w.gather_tile(p, r)), None)
    assert res, "the founder stands by something to gather"
    minds = {pid: Waiter() for pid in w.living_ids()}
    minds[p.id] = Waiter(Action("gather", {"resource": res, "hours": 1}))
    events = step(w, minds)
    assert activities.current(p)["action"] == "gather"
    assert any(e["kind"] == "activity_started" and e["actor"] == p.id for e in events)
    before = sum(p.inventory.values())
    for _ in range(3):
        step(w, minds)
    assert minds[p.id].asked == 1                       # the mind was asked once, for an hour's gathering
    assert activities.current(p) is None and sum(p.inventory.values()) > before
    obs = w.observe(p.id)
    assert any(e["kind"] == "activity_ended" for e in obs["last_events"])


def test_talk_interrupts_and_a_new_action_replaces():
    w = world()
    a, b = (w.people[x] for x in sorted(w.living_ids())[:2])
    b.pos = a.pos
    activities.start(w, a, Action("rest", {"hours": 3}))
    assert activities.busy(w, a.id)
    minds = {pid: Waiter() for pid in w.living_ids()}
    minds[b.id] = Waiter(Action("talk", {"to": a.id, "message": "Hello there"}))
    events = step(w, minds)
    assert not activities.busy(w, a.id)
    assert any(e["kind"] == "activity_ended" and e["data"]["why"] == "interrupted" for e in events)


def test_travel_walks_there_a_step_a_turn():
    w = world()
    p = someone(w)
    start = p.pos
    goal = next(q for q in sorted(w.tiles) if w.walkable(q) and 4 <= w.distance(start, q) <= 6
                and not w.validate(p, Action("travel", {"to": list(q)})))
    minds = {pid: Waiter() for pid in w.living_ids()}
    minds[p.id] = Waiter(Action("travel", {"to": list(goal)}))
    for n in range(14):
        step(w, minds)
        if tuple(p.pos) == goal:
            break
    assert tuple(p.pos) == goal and minds[p.id].asked == 1 and n >= 3


def test_sleep_lasts_the_night_and_restores():
    w = world()
    p = someone(w)
    w.turn = clock.turn_at(w, 0, 22)
    body_clock._set_energy(p, 1)
    minds = {pid: Waiter() for pid in w.living_ids()}
    minds[p.id] = Waiter(Action("sleep"))
    step(w, minds)
    while activities.busy(w, p.id):
        step(w, minds)
    assert minds[p.id].asked == 1 and 5 <= clock.time_of(w)[1] <= 6 and p.energy >= 8   # slept till dawn, rested
    w.turn = clock.turn_at(w, 1, 13)
    body_clock._set_energy(p, 10)
    assert w.validate(p, Action("sleep")) == "you're not tired"


def test_a_routine_is_a_real_day():
    from civsim.world import routine
    w = world()
    p = someone(w)
    p.genome.update(chronotype=0.5, diligence=1.0, rest=1.0)
    bl = routine.blocks(w, p)
    hours = {}
    for a, b, k in bl:
        hours[k] = hours.get(k, 0) + b - a
    assert abs(sum(hours.values()) - 24) < 1e-6
    assert hours["sleep"] == 8 and hours["eat"] == 3 and hours["work"] == 8
    assert routine.now(w, p, 3)[0] == "sleep" and routine.now(w, p, 12.5)[0] == "eat" and routine.now(w, p, 9)[0] == "work"
    p.genome["chronotype"] = 1.0                       # a late riser
    assert routine.wake_hour(p) == 8 and routine.now(w, p, 7)[0] == "sleep"
    p.genome["diligence"] = 0.3
    assert routine.work_hours(w, p) == 4
    v = w.observe(p.id)["self"]["routine"]
    assert v["now"] in ("sleep", "leisure", "eat", "work", "learn") and len(v["day"]) >= 6


def test_shared_meals_warm_the_table():
    w = world()
    a, b = (w.people[x] for x in sorted(w.living_ids())[:2])
    for p in (a, b):
        p.genome["chronotype"] = 0.5
        p.inventory["berries"] = 3
        p.satiety = 5
    b.pos = a.pos
    w.turn = clock.turn_at(w, 0, 12.25)
    before = a.acquaintances.get(b.id, 0.0)
    minds = {pid: Waiter() for pid in w.living_ids()}
    minds[a.id] = Waiter(Action("eat", {"item": "berries"}))
    minds[b.id] = Waiter(Action("eat", {"item": "berries"}))
    events = step(w, minds)
    meals = [e for e in events if e["kind"] == "meal"]
    assert len(meals) == 2 and all(e["data"]["shared"] for e in meals)
    assert a.acquaintances[b.id] > before


def test_rule_bots_sleep_at_night_and_eat_at_mealtimes():
    w = world()
    minds = build_minds(w, "rule")
    asleep_at = {}
    for _ in range(w.day_length * 2):
        step(w, minds)
        h = clock.time_of(w)[1]
        if h in (1, 2, 3):
            asleep_at.setdefault(h, []).append(
                sum(body_clock.asleep(w.people[p]) for p in w.living_ids()) / max(1, len(w.living_ids())))
    night = [x for xs in asleep_at.values() for x in xs]
    assert sum(night) / len(night) > 0.7                 # most people are asleep between 1 and 4 at night
    assert sum(w.stats[p]["eat"]["ok"] for p in w.stats) > 0
    assert w.__dict__["_skipped"] > 0.2 * (w.__dict__["_skipped"] + w.__dict__["_asked"])


def test_frames_carry_the_time_and_what_people_are_doing():
    w = world()
    p = someone(w)
    activities.start(w, p, Action("rest", {"hours": 2}))
    snap = w.snapshot()
    assert snap["time"]["clock"] == "06:00"
    me = next(x for x in snap["people"] if x["id"] == p.id)
    assert me["doing"]["action"] == "rest"


# ---------------------------------------------------------------- skills (W1-W2) and work in hours (K1)

def test_practice_makes_levels_and_a_master_brings_back_more():
    from civsim.world import skills
    w = world()
    p = someone(w)
    p.genome["vigour"] = 1.0
    assert skills.level(p, "foraging") == 0
    skills.practise(w, p, "foraging", 5)
    assert skills.level(p, "foraging") == 1 and skills.view(p)["foraging"]["level"] == "novice"
    base = w.gather_amount(p, "berries")
    skills.hours(p)["foraging"] = 150
    assert skills.level(p, "foraging") == 5 and w.gather_amount(p, "berries") >= min(base + 2, p.space())
    assert skills.speed(p, "foraging") == 0.5
    assert any(e.kind == "skill_up" for e in w._events)


def test_skills_come_from_doing_and_faster_beside_a_master():
    from civsim.world import skills
    w = world()
    a, b = (w.people[x] for x in sorted(w.living_ids())[:2])
    a.genome["vigour"] = b.genome["vigour"] = 1.0
    b.pos = a.pos
    skills.hours(b)["foraging"] = 80
    res = next(r for r in ("berries", "fiber", "reeds") if w.gather_tile(a, r))
    minds = {pid: Waiter() for pid in w.living_ids()}
    minds[a.id] = Waiter(Action("gather", {"resource": res}))
    minds[b.id] = Waiter(Action("gather", {"resource": res}))
    step(w, minds)
    assert skills.hours(a)["foraging"] == 0.5                   # a quarter hour, doubled beside an expert
    assert skills.recipe_skill(w, "stone_axe") == "stonework" or skills.recipe_skill(w, "stone_axe") == "woodwork"
    assert skills.recipe_skill(w, "hut") == "building"


def test_crafting_takes_hours_and_masters_are_quicker():
    from civsim.world import skills
    w = world()
    p = someone(w)
    r = w.recipes["stone_axe"]
    p.known_recipes.add("stone_axe")
    p.inventory.update({"wood": 4, "stone": 6})
    need = skills.work_hours(w, r)
    turns = clock.turns(w, need)
    assert turns >= 2
    minds = {pid: Waiter() for pid in w.living_ids()}
    minds[p.id] = Waiter(Action("craft", {"item": "stone_axe", "hours": need}))
    for _ in range(turns - 1):
        step(w, minds)
    assert p.count("stone_axe") == 0 and obs_work(w, p)
    step(w, minds)
    assert p.count("stone_axe") == 1
    made = [e for e in w.last_events[p.id] if e["kind"] == "crafted"]
    assert made and made[0]["data"]["quality"] in skills.QUALITY
    skills.hours(p)["stonework"] = skills.hours(p)["woodwork"] = 150
    assert skills.work_hours(w, r) * skills.speed(p, skills.recipe_skill(w, "stone_axe")) == need / 2


def obs_work(w, p):
    return w.observe(p.id)["self"]["work"]


def test_some_things_need_a_master_and_skills_fade_unused():
    from civsim.world import skills
    w = world()
    p = someone(w)
    r = w.recipes["stone_axe"]
    p.known_recipes.add("stone_axe")
    p.inventory.update({"wood": 4, "stone": 6})
    object.__setattr__(r, "min_skill", {"stonework": 4})
    assert w.validate(p, Action("craft", {"item": "stone_axe"})) == "stone axe needs an expert at stonework"
    object.__setattr__(r, "min_skill", {})
    skills.hours(p)["pottery"] = 50
    p.__dict__["skill_used"] = {"pottery": 0}
    w.turn = 40 * w.day_length
    skills.fade(w)
    assert 10 <= skills.hours(p)["pottery"] < 50


# ---------------------------------------------------------------- food chains and farming (K2-K3)

def test_fields_grow_grain_when_tended():
    from civsim.world import ecology, food
    w = world()
    p = someone(w)
    assert "field" in w.recipes and "bread" in w.resource_types and w.resource_types["bread"].food
    spot = next(q for q in sorted(w.tiles, key=lambda q: (w.distance(q, p.pos), q))
                if w.tiles[q].building_id is None and w.walkable(q) and w.terrain_by_name[w.tiles[q].terrain].buildable)
    p.pos = spot
    w.place_building("field", spot, p.id)
    while ecology.season(w)[0] == "winter":
        w.turn += w.day_length
    w.turn -= w.turn % w.day_length                     # dawn
    activities.start(w, p, Action("tend", {"hours": 4}))
    minds = {pid: Waiter() for pid in w.living_ids()}
    for _ in range(clock.turns(w, 4)):
        step(w, minds)
    b = food.field_near(w, p.pos)
    assert b.__dict__["tended"] >= 3.75
    grain = w.tiles[b.pos].resources.get("grain", 0)
    w.turn = (w.turn // w.day_length + 1) * w.day_length
    food.tick(w)
    assert w.tiles[b.pos].resources["grain"] > grain
    from civsim.world import skills
    assert skills.level(p, "farming") >= 1 and skills.hours(p)["farming"] > 3


def test_grain_to_bread_and_raw_food_spoils():
    from civsim.world import food
    w = world()
    p = someone(w)
    assert {"flour", "bread", "stew", "smoked_fish"} <= set(w.recipes)
    assert w.recipes["bread"].station == "oven" and w.recipes["flour"].station == "quern"
    p.inventory.clear()
    p.inventory.update({"berries": 10, "bread": 3})
    if not w.body.hunger:
        return
    w.turn = 5 * w.day_length
    food.tick(w)
    assert p.count("berries") == 9 and p.count("bread") == 3


# ---------------------------------------------------------------- rule bots' working day (M1, W4)

def test_rule_bots_work_their_trades_in_hours_and_live():
    import collections
    w = world()
    minds = build_minds(w, "rule")
    start = len(w.living_ids())
    kinds = collections.Counter()
    lasting = collections.Counter()
    for _ in range(w.day_length * 5):
        for e in step(w, minds):
            kinds[e["kind"]] += 1
            if e["kind"] == "activity_started":
                lasting[e["data"]["action"]] += 1
    assert len(w.living_ids()) >= 0.8 * start
    assert w.__dict__["_skipped"] > w.__dict__["_asked"]          # most turns are spent carrying something on
    assert lasting["travel"] and lasting["gather"] and lasting["sleep"]
    from civsim.world import skills
    practice = [sum(skills.hours(w.people[p]).values()) for p in w.living_ids()]
    assert sum(practice) / len(practice) > 5                     # hours of skilled work each, in 5 days
    trades = {minds[p].__dict__.get("trade") for p in w.living_ids()}
    assert len(trades - {None}) >= 2


# ---------------------------------------------------------------- research in hours (R1-R3)

def tech_world(seed=1):
    return World.from_file(generated("day-tech", **{**KW, "tech": True, "magic": True, "arcana": True,
                                                   "create": True, "peoples": True, "bands": 2}), seed=seed)


def test_study_by_the_hour_reading_ahead_and_lessons():
    from civsim.world import tech, writing
    w = tech_world()
    a, b = (w.people[x] for x in sorted(w.living_ids())[:2])
    idea = next(n for n in tech.studyable(w, a) if tech.ideas(w)[n].era == "hearth")
    hours = tech.cost(w, a.id, tech.ideas(w)[idea]) / (tech.study_rate(w, a, idea) * 4)
    assert 15 <= hours <= 200, hours                      # a Hearth idea takes days of study, not minutes
    plain = tech.study_rate(w, a, idea)
    b.known_recipes.add(idea)
    b.pos = (a.pos[0] + 2, a.pos[1]) if w.walkable((a.pos[0] + 2, a.pos[1])) else a.pos
    assert w.validate(b, Action("lesson", {"topic": idea})) is None
    assert w.validate(a, Action("lesson", {"topic": idea}))            # can't teach what you don't know
    activities.start(w, b, Action("lesson", {"topic": idea, "hours": 2}))
    assert tech.study_rate(w, a, idea) == plain * 2.0
    # a manual for an idea you're not ready for: insight toward it, kept for when you are
    hard = next(n for n, r in sorted(tech.ideas(w).items()) if n not in a.known_recipes and not tech.teachable(w, a, n))
    writing.books(w)["bk"] = {"id": "bk", "teaches": hard, "readers": [], "title": "Hard", "kind": "manual", "by": b.id,
                              "text": "", "places": []}
    writing.apply_read(w, a, {"book": "bk"})
    assert hard not in a.known_recipes and tech.insight(a).get(hard, 0) > 0
    assert "school" in w.recipes and w.recipes["school"].effects["study_bonus"] == 2.5


# ---------------------------------------------------------------- evolution with real days (E1-E2)

def test_day_genes_only_where_founders_have_them():
    import random

    from civsim.evo import genome as G
    old = G.default_genome()
    assert "diligence" not in G.clamp(old) and "diligence" not in G.child_genome(old, old, random.Random(1))
    a = G.with_day_genes(old, random.Random(1))
    b = G.with_day_genes(old, random.Random(2))
    kid = G.child_genome(a, b, random.Random(3))
    assert all(g in kid for g in G.DAY_GENES) and all(G.DAY_GENES[g][0] <= kid[g] <= G.DAY_GENES[g][1] for g in G.DAY_GENES)
    strong = {**a, "hands": 1.6, "mind": 1.6, "vigour": 1.6}
    assert G.hunger_rate(strong) > G.hunger_rate({**a, "hands": 1, "mind": 1, "vigour": 1})
    assert "deft" in G.describe(strong)
    w = world()
    assert all("diligence" in p.genome for p in w.people.values())


def test_evolution_worlds_with_real_days_report_the_day_genes():
    from civsim.evo import worldgen
    from civsim.evo.metrics import evaluate
    spec = worldgen.generate(worldgen.WORLD_DEFAULT, seed=1, day=True, life={"shadow": True})
    assert spec["clock"]["minutes_per_turn"] == 15 and all("vigour" in p["genome"] for p in spec["people"])
    m = evaluate(spec, 96 * 2, 1)
    assert {"chronotype", "diligence", "hands", "mind", "vigour"} <= set(m["genes_end"]) and m["final_pop"] > 0
    plain = worldgen.generate(worldgen.WORLD_DEFAULT, seed=1)
    assert "clock" not in plain and "vigour" not in plain["people"][0]["genome"]


# ---------------------------------------------------------------- the planner plans days (M2-M3)

def test_the_planner_plans_its_day_in_hours():
    from civsim.mind.backends.planner_bot import PlannerBackend
    from civsim.mind.llm.plan_prompt import plan_system
    from civsim.mind.mind import Mind
    from tests.test_planner import Scripted, plan
    w = world()
    p = someone(w)
    res = next(r for r in ("berries", "fiber", "reeds", "wood", "stone") if w.gather_tile(p, r))
    w.gather_tile(p, res).resources[res] = 30                        # enough for two hours
    p.inventory.clear()
    client = Scripted(plan({"do": "gather", "resource": res, "hours": 2}, {"do": "rest", "hours": 1}, text="a day's work"))
    be = PlannerBackend(seed=1, client=client)
    mind = Mind(person_id=p.id, backend=be, traits=p.traits)
    w.turn = clock.turn_at(w, 0, 8)                                   # after waking: the day is planned
    minds = {pid: Waiter() for pid in w.living_ids()}
    minds[p.id] = mind
    step(w, minds)
    assert "A new day begins" in client.prompts[0] and "It is 08:00 (morning)" in client.prompts[0]
    assert '"hours": N' in plan_system(w.observe(p.id))
    assert activities.current(p)["action"] == "gather" and activities.current(p)["until"] - w.turn >= 6
    for _ in range(7):
        step(w, minds)
    assert len(client.prompts) == 1 and p.count(res) >= 6             # two hours of work, one call
    step(w, minds)
    assert be.plan.i >= 1                                             # the gathering step is done
    # night: sleep comes without a call
    w.turn = clock.turn_at(w, 0, 2)                                    # 2 in the morning: everyone's bedtime
    activities.end(w, p, "test")
    calls = len(client.prompts)
    step(w, minds)
    assert len(client.prompts) == calls and (activities.current(p) or {}).get("action") in ("sleep", "travel")


# ---------------------------------------------------------------- apprentices, orders, more to make (W3, W5, K4-K5)

def test_an_apprentice_learns_twice_as_fast_near_their_master():
    from civsim.world import skills, work
    w = world()
    a, m = (w.people[x] for x in sorted(w.living_ids())[:2])
    m.pos = a.pos
    skills.hours(m)["farming"] = 40                                  # a journeyman farmer
    skills.hours(a)["farming"] = 1
    assert w.validate(a, Action("apprentice", {"master": m.id})) is None
    assert w.validate(m, Action("apprentice", {"master": a.id}))     # an apprentice can't teach
    minds = {pid: Waiter() for pid in w.living_ids()}
    minds[a.id] = Waiter(Action("apprentice", {"master": m.id}))
    events = step(w, minds)
    assert work.master_of(a) == m.id and any(e["kind"] == "took_apprentice" for e in events)
    a.genome["vigour"] = 1.0
    before = skills.hours(a)["farming"]
    skills.after_actions(w, [(a, Action("tend", {}))])
    assert skills.hours(a)["farming"] - before == 0.5                # beside the master, whatever they're doing
    skills.hours(a)["farming"] = 31
    w.turn = (w.turn // w.day_length + 1) * w.day_length
    work.tick(w)
    assert work.master_of(a) is None                                 # a journeyman now: done


def test_work_orders_pay_on_delivery_and_lapse():
    from civsim.world import work
    w = world()
    a, b = (w.people[x] for x in sorted(w.living_ids())[:2])
    item = next(n for n, r in sorted(w.recipes.items()) if r.kind == "item")
    a.inventory.update({"berries": 5})
    assert w.validate(a, Action("order", {"item": item, "count": 1, "pay": {"berries": 9}}))   # can't pay that
    minds = {pid: Waiter() for pid in w.living_ids()}
    minds[a.id] = Waiter(Action("order", {"item": item, "count": 1, "pay": {"berries": 3}}))
    step(w, minds)
    (oid, o), = work.orders(w).items()
    assert a.count("berries") == 2 and w.observe(b.id)["self"]["orders"][0]["id"] == oid
    b.pos = a.pos
    b.inventory[item] = 1
    pay_before = b.count("berries")
    minds[b.id] = Waiter(Action("fill", {"order": oid}))
    events = step(w, minds)
    assert any(e["kind"] == "order_filled" for e in events)
    assert a.count(item) >= 1 and b.count("berries") == pay_before + 3 and not work.orders(w)
    minds[a.id] = Waiter(Action("order", {"item": item, "count": 1, "pay": {"berries": 2}}))
    step(w, minds)
    w.turn += work.ORDER_DAYS * w.day_length + w.day_length - w.turn % w.day_length
    work.tick(w)
    assert not work.orders(w) and a.count("berries") == 2           # lapsed, pay back


def test_more_to_make_clothes_beds_tools_and_light():
    from civsim.world import skills
    w = world()
    for n in ("clothes", "sickle", "net", "bed"):
        assert n in w.recipes, n
    p = someone(w)
    assert w.items["sickle"].gather_bonus["grain"] == 2
    w.turn = clock.turn_at(w, 0, 2)
    p.pos = next(q for q in sorted(w.tiles) if w.walkable(q) and not w.buildings_near(q, "cook_bonus"))
    assert skills.light(w, p) == 0.5
    p.inventory["torch"] = 1
    assert skills.light(w, p) == 1.0


# ---------------------------------------------------------------- routines that spread (E3)

def test_habits_pass_to_children_and_spread_from_the_successful():
    from civsim.world import routine
    w = world()
    a, b = (w.people[x] for x in sorted(w.living_ids())[:2])
    w.turn = w.day_length                                         # a dawn
    routine.spread(w)
    assert routine.habits(a) == {"wake": 0.0, "work": 0.0}       # founders start with none
    b.pos = a.pos
    b.__dict__["habits"] = {"wake": -1.0, "work": 2.0}
    b.__dict__["skills"] = {"farming": 100}                      # b's life looks worth copying
    before = routine.work_hours(w, a)
    for d in range(2, 200):
        w.turn = d * w.day_length
        routine.spread(w)
        if routine.habits(a).get("work", 0) > 1:
            break
    assert routine.habits(a)["work"] > 1 and routine.work_hours(w, a) > before
    kid_parents = (a.id, b.id)
    from civsim.body.person import Person
    kid = Person(id="kid", name="Kid", pos=a.pos, genome=dict(a.genome), parents=kid_parents, born_turn=w.turn)
    w.add_person(kid)
    w.turn += w.day_length
    routine.spread(w)
    assert 0 < routine.habits(kid)["work"] < 2                   # softened, with a little drift


# ---------------------------------------------------------------- evolving the day's rules (E4)

def test_a_rules_genome_changes_the_world_and_is_scored():
    import random

    from civsim.evo import rules
    from civsim.world import skills
    g = rules.mutate(rules.DEFAULT, random.Random(1), rate=1.0)
    assert all(rules.RULE_GENES[k][0] <= v <= rules.RULE_GENES[k][1] for k, v in g.items())
    spec = json.loads(json.dumps(generate(seed=7, name="r", **KW)))
    rules.apply_rules(spec, {**rules.DEFAULT, "craft_hours": 2.0, "hunger_per_hour": 0.3})
    w = World(spec, seed=1)
    assert skills.work_hours(w, w.recipes["stone_axe"]) == 2 * skills.work_hours(world(), world().recipes["stone_axe"])
    assert body_clock.rates(w)["hunger_per_hour"] == 0.3
    m = rules.evaluate(rules.DEFAULT, 1, 1)
    assert {"fitness", "making_share", "trades", "variety"} <= set(m) and m["fitness"] > 0
    assert rules.cell(m).count(",") == 1


def test_skilled_work_leads_toward_ideas():
    from civsim.world import skills, tech
    w = tech_world()
    p = someone(w)
    idea = next(i for i in skills.SKILL_IDEAS["farming"] if i in tech.ideas(w) and i not in p.known_recipes
                and all(d in p.known_recipes for d in tech.ideas(w)[i].requires_known))
    skills.practise(w, p, "farming", 10)
    assert tech.insight(p).get(idea, 0) >= 1.0 and idea not in p.known_recipes     # insight, not the idea itself


def test_worlds_can_start_from_evolved_rules_and_founders(tmp_path):
    from civsim.evo import genome as G
    from civsim.world.day import from_archive
    arch = {"archive": {"0,0": {"fitness": 1.0, "rules": {"craft_hours": 1.5}},
                        "1,1": {"fitness": 3.0, "rules": {"craft_hours": 0.6, "hunger_per_hour": 0.3}}}}
    ga = {"best_genome": {**G.default_genome(), "kin": 2.2, "metabolism": 0.8}}
    (tmp_path / "rules.json").write_text(json.dumps(arch))
    (tmp_path / "ga.json").write_text(json.dumps(ga))
    spec = json.loads(json.dumps(generate(seed=7, name="a", **KW)))
    from_archive(spec, str(tmp_path / "rules.json"), str(tmp_path / "ga.json"))
    assert spec["day"]["rules"]["craft_hours"] == 0.6 and spec["body"]["hunger_per_hour"] == 0.3
    assert all(1.9 < p["genome"]["kin"] <= 2.5 and "vigour" in p["genome"] for p in spec["people"])
    World(spec, seed=1)


def test_without_hunger_a_mealtime_together_is_a_meal():
    w = World(json.loads(json.dumps(generate(seed=7, name="nh", **{**KW, "hunger": False}))), seed=1)
    a, b = (w.people[x] for x in sorted(w.living_ids())[:2])
    for p in (a, b):
        p.genome["chronotype"] = 0.5
        p.inventory.clear()
    b.pos = a.pos
    w.turn = clock.turn_at(w, 0, 12.25)
    minds = {pid: Waiter() for pid in w.living_ids()}
    events = step(w, minds)
    assert {e["actor"] for e in events if e["kind"] == "meal" and e["data"]["shared"]} >= {a.id, b.id}
    assert len([e for e in step(w, minds) if e["kind"] == "meal" and e["actor"] == a.id]) == 0   # once a mealtime


# ---------------------------------------------------------------- playing a real day (P3)

def test_playing_a_day_sleep_speeds_the_night_and_crafts_last(tmp_path):
    from civsim.sim.live import SLEEP_TICK, LiveSim
    from civsim.sim.runner import LLMOptions
    w = world()
    s = LiveSim(w, build_minds(w, "rule"), "rule", LLMOptions(), tmp_path, tick_seconds=0, checkpoint_every=0)
    try:
        s.step_once()
        pid = sorted(w.living_ids())[0]
        s.control({"play": {"as": pid}})
        w.turn = clock.turn_at(w, 0, 22) - 1
        s.control({"play": {"act": {"type": "sleep", "params": {}}}})
        s.step_once()
        assert s._player_asleep() and SLEEP_TICK < 1
        s.control({"play": {"act": {"type": "rest", "params": {"hours": 1}}}})      # day acts take hours
        with __import__("pytest").raises(ValueError):
            s.control({"play": {"act": {"type": "fly", "params": {}}}})
    finally:
        s.stop(save=False)


def test_a_people_chooses_a_research_focus_and_studies_it_faster():
    from civsim.world import tech
    w = tech_world()
    p = someone(w)
    idea = tech.studyable(w, p)[0]
    plain = tech.study_rate(w, p, idea)
    tech.insight(p)[idea] = 5
    w.turn = w.day_length
    tech.tick(w)
    band = str(tech._band(w, p.id))
    assert tech.ledger(w)[band]["focus"] == idea
    assert tech.study_rate(w, p, idea) == plain * tech.FOCUS_BONUS
    assert w.observe(p.id)["tech"]["people_focus"] == idea


def test_journals_see_skills_as_goals_that_take_days():
    from civsim.mind.llm.plan_prompt import mastery_lines
    me = {"skills": {"farming": {"level": "apprentice", "hours": 22.0, "to_next": 8.0},
                     "foraging": {"level": "novice", "hours": 4.0, "to_next": 6.0}}, "master": "p2"}
    lines = mastery_lines(me)
    assert "About 6 more hours of foraging would make them an apprentice" in lines[0] and "apprentice" in lines[1]
    assert mastery_lines({}) == []


# ---------------------------------------------------------------- brains (B2)

def test_thinking_can_be_turned_off_and_models_without_it_still_answer():
    from civsim.mind.llm.client import DecisionsError
    from civsim.mind.llm.local import LocalChoiceClient
    sent = []

    def fake_http(path, body=None):
        sent.append(dict(body))
        if "think" in body and body["model"] == "old":
            raise DecisionsError('HTTP 400: "old" does not support thinking')
        return {"message": {"content": '{"ok": true}'}, "prompt_eval_count": 1, "eval_count": 1}
    for model in ("new", "old"):
        c = LocalChoiceClient(model, think=False)
        c._http = fake_http
        assert c._chat_live("s", "u", {"type": "object"}, 20) == '{"ok": true}'
    assert sent[0]["think"] is False and sent[0]["format"] == {"type": "object"}     # constrained JSON, no thinking
    assert "think" not in sent[-1] and c.think is None                              # the old model: asked again
    from civsim.sim.runner import LLMOptions
    assert LLMOptions(think="big").think == "big"


def test_models_without_constrained_json_are_asked_plainly():
    from civsim.mind.llm.client import DecisionsError
    from civsim.mind.llm.local import LocalChoiceClient
    sent = []

    def mlx_http(path, body=None):
        sent.append(dict(body))
        if "format" in body:
            raise DecisionsError('HTTP 500: {"error":"structured output is unavailable"}')
        return {"message": {"content": '{"ok": true}'}}
    c = LocalChoiceClient("mlx-model", think=False)
    c._http = mlx_http
    assert c._chat_live("s", "u", {"type": "object"}, 20) == '{"ok": true}'
    assert "format" not in sent[-1] and not c._schema_ok
    c._chat_live("s", "u", {"type": "object"}, 20)
    assert len(sent) == 3                                       # remembered: no second refusal
