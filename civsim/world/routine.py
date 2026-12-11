"""Daily routines and meals (C5-C6 of docs/day-plan.md).

**The routine** says what a person's day is for, hour by hour: sleep, meals, work, leisure (and learning, for
children). It is worked out from who they are, not stored, so it changes as they age:

- **sleep**: 8 hours (up to 9 for those who need rest), ending at their waking hour: 6, earlier or later by their
  chronotype gene (E1; ±2 hours);
- **meals**: breakfast an hour after waking, the noon meal at 12, supper at 19;
- **work**: about 8 hours (5-10 by the diligence gene, E1; elders 60%), the morning till noon and the afternoon;
- **learn** instead of work for children; a people's **rest day** (every 7th) turns work into leisure;
- **leisure** is the rest of the waking day: talk, read, family, art.

Minds see it in the observation ("now: work until 12:00, then eat") and choose; nothing makes them follow it.

**Meals.** Eating at a mealtime is a meal. Eating it within 2 tiles of others eating is a shared meal: a little
more energy and a warmer acquaintance with each one at the table (`meal` events). In worlds without hunger, meals
still happen for the energy and the company: there, a mealtime spent within 2 tiles of others is a shared meal,
food or no food.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

MEALS = {"breakfast": None, "noon meal": 12.0, "supper": 19.0}   # breakfast: an hour after waking
MEAL_HOURS = 1.0
MEAL_ENERGY = 0.5           # a meal's energy; shared, twice that
TABLE_RANGE = 2
TABLE_WARMTH = 0.05         # acquaintance gained with each person at the table
REST_DAY = 7


def enabled(world: "World") -> bool:
    return bool((world.spec.get("day") or {}).get("routines"))


def habits(person) -> dict:
    """E3: routines as culture. Learned shifts to the waking hour and the working day, on top of the genes."""
    return person.__dict__.get("habits") or {}


def wake_hour(person) -> float:
    h = 6 + 4 * (person.genome.get("chronotype", 0.5) - 0.5) + habits(person).get("wake", 0.0)
    return round(max(4.0, min(9.0, h)), 2)


def sleep_hours(person) -> float:
    return 8 + min(1.0, max(0.0, (person.genome.get("rest", 1.0) - 1.0) * 0.7))


def work_hours(world: "World", person) -> float:
    from civsim.world import lifecycle
    h = max(4.0, min(11.0, 8 * person.genome.get("diligence", 1.0) + habits(person).get("work", 0.0)))
    if world.life is not None and lifecycle.age(world, person) > 0.8 * lifecycle.lifespan(world, person):
        h *= 0.6
    if (world.spec.get("day") or {}).get("calendar"):  # the farming calendar: long harvest days, short winter ones
        from civsim.world import ecology
        h = max(3.0, h + {"autumn": 1.0, "winter": -1.5}.get(ecology.season(world)[0], 0.0))
    return round(h, 2)


def child(world: "World", person) -> bool:
    from civsim.world import lifecycle
    return world.life is not None and lifecycle.age(world, person) < lifecycle.adult_age(world, person)


def rest_day(world: "World") -> bool:
    return bool((world.spec.get("day") or {}).get("rest_day")) and (world.turn // world.day_length) % REST_DAY == REST_DAY - 1


def blocks(world: "World", person) -> list[tuple[float, float, str]]:
    """[(from hour, to hour, kind)] over a day starting at the waking hour; hours may pass 24."""
    wake = wake_hour(person)
    bed = wake + 24 - sleep_hours(person)
    out = [(wake, wake + 1, "leisure"), (wake + 1, wake + 1 + MEAL_HOURS, "eat")]
    t = wake + 1 + MEAL_HOURS
    work = "learn" if child(world, person) else ("leisure" if rest_day(world) else "work")
    hours = 6.0 if work == "learn" else work_hours(world, person)
    noon = MEALS["noon meal"] if MEALS["noon meal"] > t else t + 3
    morning = min(hours, noon - t)
    out.append((t, t + morning, work))
    out.append((noon, noon + MEAL_HOURS, "eat"))
    t = noon + MEAL_HOURS
    left = hours - morning
    supper = max(MEALS["supper"], t + left)
    if left > 0:
        out.append((t, t + left, work))
        t += left
    if supper > t:
        out.append((t, supper, "leisure"))
    out.append((supper, supper + MEAL_HOURS, "eat"))
    if bed > supper + MEAL_HOURS:
        out.append((supper + MEAL_HOURS, bed, "leisure"))
    out.append((bed, wake + 24, "sleep"))
    return out


def now(world: "World", person, h: float | None = None) -> tuple[str, float, str]:
    """(what the routine says now, the hour it ends, what comes next)."""
    from civsim.world import clock
    h = clock.hour(world) if h is None else h
    bl = blocks(world, person)
    wake = bl[0][0]
    x = h if h >= wake else h + 24
    for i, (a, b, kind) in enumerate(bl):
        if a <= x < b:
            return kind, b % 24, bl[(i + 1) % len(bl)][2]
    return "leisure", (x + 1) % 24, "leisure"


def view(world: "World", person) -> dict:
    from civsim.world import clock
    kind, until, nxt = now(world, person)
    return {"now": kind, "until": clock.hhmm(until), "next": nxt, "wake": clock.hhmm(wake_hour(person)),
            "work_hours": work_hours(world, person),
            "day": [f"{clock.hhmm(a)}-{clock.hhmm(b)} {k}" for a, b, k in blocks(world, person)]}


# ---------------------------------------------------------------- P3: choosing your own routine

def validate_set(world: "World", person, params) -> str | None:
    """`set_routine {wake, work}`: keep a waking hour (4-9) and working hours (4-11) of your own choosing."""
    if not enabled(world):
        return "there are no routines in this world"
    for k, lo, hi in (("wake", 4, 9), ("work", 4, 11)):
        v = params.get(k)
        if v is None:
            continue
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not lo <= v <= hi:
            return f"{k} must be a number from {lo} to {hi}"
    if params.get("wake") is None and params.get("work") is None:
        return "say when you'll wake (wake) or how many hours you'll work (work)"
    return None


def apply_set(world: "World", person, params) -> None:
    """Habits are what's kept on top of the genes (E3), so a chosen routine is a habit: others may copy it."""
    h = dict(habits(person))
    if params.get("wake") is not None:
        h["wake"] = round(float(params["wake"]) - (6 + 4 * (person.genome.get("chronotype", 0.5) - 0.5)), 2)
    if params.get("work") is not None:
        h["work"] = round(float(params["work"]) - 8 * person.genome.get("diligence", 1.0), 2)
    person.__dict__["habits"] = h
    world.emit("routine_set", person.id, {"wake": wake_hour(person), "work": work_hours(world, person)})


# ---------------------------------------------------------------- E3: routines that spread

COPY_CHANCE = 0.05          # a day: an adult takes up the habits of the most successful person they know close by
COPY_RANGE = 8
HABIT_SIGMA = 0.25          # hours of drift when a habit is passed on
SOFTEN = 0.5                # a child takes half of the parents' habits (and its own genes do the rest)


def success(world: "World", person) -> float:
    """What makes a life look worth copying: standing, children, comfort (a house), skill."""
    from civsim.world import skills
    st = 0.0
    if world.spec.get("society"):
        from civsim.world import society
        st = society.state(world)["standing"].get(person.id, 0.0)
    kids = sum(1 for q in world.people.values() if person.id in q.parents)
    house = 1.0 if any(b.owner_id == person.id and world.recipes.get(b.type) is not None
                       and world.recipes[b.type].effects.get("rest_bonus") for b in world.buildings.values()) else 0.0
    return st + 2 * kids + 2 * house + sum(skills.hours(person).values()) / 20


def _drift(world: "World", h: dict) -> dict:
    return {k: round(max(-3.0, min(3.0, v + world.rng.gauss(0, HABIT_SIGMA))), 3) for k, v in h.items()}


def spread(world: "World") -> None:
    """At dawn: children who have none take softened habits from their parents; now and then an adult copies the
    habits of the most successful person within reach, with a little drift."""
    if world.turn % world.day_length:
        return
    living = world.living_ids()
    for pid in living:
        p = world.people[pid]
        if "habits" not in p.__dict__:
            par = [world.people[q] for q in p.parents if q in world.people]
            base = {k: SOFTEN * sum(habits(q).get(k, 0.0) for q in par) / len(par) for k in ("wake", "work")} \
                if par else {"wake": 0.0, "work": 0.0}
            p.__dict__["habits"] = _drift(world, base) if par else base
            continue
        if child(world, p) or world.rng.random() >= COPY_CHANCE:
            continue
        near = [world.people[q] for q in living if q != pid and world.distance(world.people[q].pos, p.pos) <= COPY_RANGE]
        if not near:
            continue
        best = max(near, key=lambda q: (success(world, q), q.id))
        if success(world, best) > success(world, p) + 1:
            p.__dict__["habits"] = _drift(world, dict(habits(best)) or {"wake": 0.0, "work": 0.0})
            world.emit("habits_copied", pid, {"from": best.id, "habits": p.__dict__["habits"]}, [best.id])


def tick(world: "World") -> None:
    """Meals: who ate at a mealtime this turn, and with whom."""
    from civsim.world import body_clock
    eaters = [e for e in world._events if e.turn == world.turn and e.kind == "ate" and e.actor in world.people]
    at_meal = [e.actor for e in eaters if now(world, world.people[e.actor])[0] == "eat"]
    if not world.body.hunger:                          # no hunger: a mealtime spent together is a meal all the same
        table = [pid for pid in world.living_ids() if now(world, world.people[pid])[0] == "eat"
                 and not world.people[pid].__dict__.get("depth")]
        at_meal += [pid for pid in table if pid not in at_meal and any(
            q != pid and world.distance(world.people[q].pos, world.people[pid].pos) <= TABLE_RANGE for q in table)]
    if not at_meal:
        return
    done = world.__dict__.setdefault("_meals", {})
    day = world.turn // world.day_length
    for pid in sorted(set(at_meal)):
        p = world.people[pid]
        key = (day, now(world, p)[1])
        if done.get(pid) == key:
            continue                                   # one meal per mealtime
        done[pid] = key
        table = sorted(q for q in set(at_meal) if q != pid and world.distance(world.people[q].pos, p.pos) <= TABLE_RANGE)
        body_clock._set_energy(p, body_clock.energy_of(p) + MEAL_ENERGY * (2 if table else 1))
        for q in table:
            p.acquaintances[q] = round(min(1.0, p.acquaintances.get(q, 0.0) + TABLE_WARMTH), 4)
        world.emit("meal", pid, {"with": table, "shared": bool(table)}, table)
    if len(done) > 4 * max(1, len(world.living_ids())):
        for pid in [k for k in done if k not in world.people or not world.people[k].alive]:
            del done[pid]
