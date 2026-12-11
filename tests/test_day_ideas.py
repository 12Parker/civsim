"""Ideas from the night of the day plan (docs/day-ideas.md), built: animals keep hours and a night watch; forage
by area; market days; guilds; a farming calendar."""
from civsim.protocol.actions import Action
from civsim.world import animals, clock
from tests.test_day import fresh, world


def _wolf_by(w, p):
    a = animals.spawn(w, "wolf", p.pos)
    a.satiety = 0
    w.spec["animals"]["wolf"]["bold"] = 1.0
    return a


def _night(w):
    w.turn = clock.turn_at(w, 1, 23)


def test_wolves_lie_up_by_day_and_hunt_by_night():
    w = world()
    assert w.spec["day"]["animal_hours"]
    p = w.people[sorted(w.living_ids())[0]]
    p.health = 5
    a = _wolf_by(w, p)
    w.turn = clock.turn_at(w, 1, 12)
    pos = a.pos
    animals.tick(w)
    assert a.pos == pos and p.health == 5                                   # noon: lying up
    _night(w)
    w._events.clear()
    animals.tick(w)
    assert p.health < 5 and any(e.kind == "attacked" for e in w._events)


def test_a_watch_drives_wolves_off_the_camp():
    w = world()
    p, q = (w.people[x] for x in sorted(w.living_ids())[:2])
    q.pos = p.pos
    p.health = q.health = 5
    _wolf_by(w, p)
    assert w.validate(q, Action("watch", {"hours": 3})) is None
    q.__dict__["activity"] = {"action": "watch", "params": {}, "started": 0, "until": 10 ** 6, "turns": 1, "reason": ""}
    _night(w)
    w._events.clear()
    animals.tick(w)
    assert p.health == 5 and any(e.kind == "drove_off" and e.actor == q.id for e in w._events)


def test_old_worlds_animals_keep_no_hours():
    w = fresh(day=False)
    assert not (w.spec.get("day") or {}).get("animal_hours")
    assert animals.awake(w, animals.rules(w, "wolf"))
    assert "no keeping watch" in w.validate(w.people[sorted(w.living_ids())[0]], Action("watch", {}))


def test_foraging_gathers_from_the_land_around_without_walking():
    from civsim.world import forage
    w = world()
    p = w.people[sorted(w.living_ids())[0]]
    pos = p.pos
    here = w.tiles[pos].resources
    near = next(q for q in w.grid.within(pos, 2, w.width, w.height) if q != pos and w.walkable(q))
    for q in w.grid.within(pos, 2, w.width, w.height):
        w.tiles[q].resources.pop("berries", None)
    w.tiles[near].resources["berries"] = 5
    assert w.validate(p, Action("forage", {"resource": "berries"})) is None
    before = p.count("berries")
    forage.apply(w, p, {"resource": "berries"})
    assert p.pos == pos and p.count("berries") > before and w.tiles[near].resources["berries"] < 5
    w.tiles[near].resources["berries"] = 0
    assert "no berries within 2" in w.validate(p, Action("forage", {"resource": "berries"}))
    assert here is w.tiles[pos].resources
    assert "no foraging" in fresh(day=False).validate(p, Action("forage", {"resource": "berries"}))


def test_rule_foragers_forage_an_area():
    from civsim.sim.runner import build_minds, step
    w = world(founders=8)
    minds = build_minds(w, "rule")
    n = 0
    for _ in range(96 * 4):
        n += sum(1 for e in step(w, minds) if e["kind"] == "gathered" and (e["data"] or {}).get("forage"))
    assert n > 0


def _field(w, p):
    for q in [p.pos] + w.grid.neighbors(p.pos) + w.grid.within(p.pos, 3, w.width, w.height):
        if w.walkable(q) and w.tiles[q].building_id is None and w.terrain_at(q).buildable:
            p.pos = q
            return w.place_building("field", q, owner=p.id)
    raise AssertionError("no free ground")


def _season_turn(w, name, day=0):
    from civsim.world import ecology
    n = ecology._season_length(w)
    return ["spring", "summer", "autumn", "winter"].index(name) * n + day * w.day_length


def test_the_farming_calendar_sowing_harvest_and_seasonal_days():
    from civsim.world import food, routine
    w = world()
    p = w.people[sorted(w.living_ids())[0]]
    b = _field(w, p)
    w.turn = _season_turn(w, "spring") + 8
    food.apply_tend(w, p, {})
    assert b.__dict__["sown"]
    w.turn = _season_turn(w, "summer") + 8
    b.__dict__["tended"] = 4.0
    w.tiles[p.pos].resources["grain"] = 0
    w.turn = _season_turn(w, "summer", 1)
    food.tick(w)
    sown = w.tiles[p.pos].resources["grain"]
    b.__dict__["sown"] = False
    b.__dict__["tended"] = 4.0
    w.tiles[p.pos].resources["grain"] = 0
    w.turn = _season_turn(w, "summer", 2)
    food.tick(w)
    assert 0 < w.tiles[p.pos].resources["grain"] < sown                      # unsown: half
    assert sum((w.__dict__.get("harvest") or {}).get("0", {}).values()) == sown + w.tiles[p.pos].resources["grain"]
    summer = routine.work_hours(w, p)
    w.turn = _season_turn(w, "autumn")
    assert routine.work_hours(w, p) == summer + 1.0
    w.turn = _season_turn(w, "winter")
    assert routine.work_hours(w, p) == max(3.0, summer - 1.5)
    food.tick(w)
    assert not b.__dict__.get("sown")


def test_the_autumn_festival_is_a_harvest_home():
    from civsim.world import society
    w = world()
    ids = sorted(w.living_ids())
    assert society.enabled(w, "festivals")
    w.__dict__["harvest"] = {str(society.band(w, ids[0])): {ids[0]: 9}}
    b = society.band(w, ids[0])
    w.__dict__.setdefault("settlements", {})[str(b)] = {"pos": list(w.people[ids[0]].pos), "name": "Field Hold"}
    w.turn = _season_turn(w, "autumn") + w.day_length // 2
    pos, _ = society.festival_place(w, society.band(w, ids[0]))
    for q in ids:
        w.people[q].pos = tuple(pos)
    w._events.clear()
    society._festivals(w, society.state(w))
    fest = [e for e in w._events if e.kind == "festival"]
    assert fest and fest[0].data["harvest"] == 9 and fest[0].data["farmers"] == [ids[0]]


def _market_world():
    from civsim.world import work
    w = world()
    a, b = (w.people[x] for x in sorted(w.living_ids())[:2])
    w.__dict__.setdefault("settlements", {})["0"] = {"pos": list(a.pos), "name": "Ford Market"}
    return w, a, b, work


def test_on_market_day_orders_are_filled_at_the_market():
    w, a, b, work = _market_world()
    item = next(n for n, r in sorted(w.recipes.items()) if r.kind == "item")
    a.add("berries", 4)
    work.apply_order(w, a, {"item": item, "count": 1, "pay": {"berries": 2}})
    (oid,) = work.orders(w)
    mx, my = a.pos
    a.pos = next(q for q in w.grid.within((mx, my), 3, w.width, w.height) if w.distance(q, (mx, my)) == 3 and w.walkable(q))
    b.pos = next(q for q in w.grid.within((mx, my), 3, w.width, w.height)
                 if w.distance(q, (mx, my)) <= 3 and w.distance(q, a.pos) > work.ORDER_REACH and w.walkable(q))
    b.add(item, 1)
    w.turn = 2 * w.day_length                                               # not market day
    assert "take it to" in w.validate(b, Action("fill", {"order": oid}))
    w.turn = work.MARKET_ON * w.day_length
    assert work.market_day(w) and w.validate(b, Action("fill", {"order": oid})) is None
    assert w.observe(b.id)["self"]["market"] == [mx, my]
    w._events.clear()
    work.tick(w)
    assert any(e.kind == "market_day" and e.data["place"] == "Ford Market" for e in w._events)


def test_experts_form_a_guild_and_others_join():
    from civsim.world import skills
    w, a, b, work = _market_world()
    for p in (a, b):
        skills.hours(p)["smithing"] = 80.0
    w.turn = w.day_length
    w._events.clear()
    work.tick(w)
    formed = [e for e in w._events if e.kind == "guild_formed"]
    assert formed and set(formed[0].data["members"]) == {a.id, b.id} and work.guild_of(w, a.id)
    c = w.people[sorted(w.living_ids())[2]]
    skills.hours(c)["smithing"] = 76.0
    w.turn += w.day_length
    w._events.clear()
    work.tick(w)
    assert any(e.kind == "guild_joined" and e.actor == c.id for e in w._events)
