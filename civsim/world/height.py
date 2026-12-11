"""T4 of docs/terrain-plan.md: height that the rules care about (geo worlds only; spec "geo": true).

- **Climbing costs energy:** stepping up CLIMB_M or more costs an extra point of energy.
- **Cliffs stop you:** a rise of more than CLIFF_M in one step can't be climbed. Everything else can, peaks and
  glaciers included: mountains are an undertaking, not a wall.
- **Cold up high:** where it's freezing (above the snowline: cold climate and height), people who aren't sheltered
  and carry nothing warm (hide, leather, cloth) tire faster and slowly lose health, down to 1 but no further.
- **Sight with height:** observation radius grows by one tile per SIGHT_STEP_M above SIGHT_FROM_M, up to
  SIGHT_MAX extra. From a peak you see the far side.

Heights come from the world's stored geography (civsim.world.geo); nothing here touches world.rng.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

CLIMB_M = 60
CLIFF_M = 350
GEAR, GEAR_CLIFF_M = "climbing_gear", 900   # with rope and spikes: faces up to this, and climbing costs half
FREEZING = 0.12            # tile temperature (0..1) below which it's freezing
COLD_EVERY = 4             # turns between the cold's bites
SIGHT_FROM_M, SIGHT_STEP_M, SIGHT_MAX = 200, 350, 5
WARM_PROPERTY = "warm"


def enabled(world: "World") -> bool:
    return bool(world.spec.get("geo")) and (world.spec.get("chunks") or {}).get("version") == 2


def metres(world: "World", pos) -> float:
    """The ground's height in metres (a lake's tile: its water level)."""
    cache = world.__dict__.setdefault("_metres", {})
    m = cache.get(pos)
    if m is None:
        from civsim.world import geo
        p = world.spec["chunks"]
        m = geo.height_m(p, pos[0], pos[1])
        level = geo.field(p).lake_level(pos[0], pos[1])
        if level and m < level:
            m = float(level)
        cache[pos] = m
    return m


def temperature(world: "World", pos) -> float:
    cache = world.__dict__.setdefault("_temps", {})
    t = cache.get(pos)
    if t is None:
        from civsim.world import geo
        t = cache[pos] = geo.climate_at(world.spec["chunks"], pos[0], pos[1], metres(world, pos))[0]
    return t


def geared(person) -> bool:
    return person.count(GEAR) > 0


def move_error(world: "World", person, target) -> str | None:
    rise = metres(world, target) - metres(world, person.pos)
    limit = GEAR_CLIFF_M if geared(person) else CLIFF_M
    if rise > limit:
        return f"too steep to climb there (a {round(rise)} m cliff{'' if geared(person) else '; climbing gear would help'})"
    return None


def after_move(world: "World", person, old) -> None:
    rise = metres(world, person.pos) - metres(world, old)
    if rise >= (2 * CLIMB_M if geared(person) else CLIMB_M) and person.energy > 0:
        person.energy -= 1
        world.emit("climbed", person.id, {"metres": round(metres(world, person.pos)), "rise": round(rise)})
    if rise > 0 and world.spec.get("writing"):          # (worlds made with the climbing and writing rules)
        _summit(world, person)


def peaks(world: "World") -> dict:
    p = world.__dict__.get("_peaks")
    if p is None:
        p = world.__dict__["_peaks"] = {tuple(lm["pos"]): lm for lm in world.spec.get("landmarks", [])
                                         if lm.get("kind") == "peak"}
    return p


def _summit(world: "World", person) -> None:
    """Standing on a peak: a summit. The first to stand there is remembered."""
    lm = peaks(world).get(tuple(person.pos))
    if lm is None:
        return
    mine = person.__dict__.setdefault("summits", [])
    if lm["id"] in mine:
        return
    mine.append(lm["id"])
    record = world.__dict__.setdefault("summits", {})
    first = lm["id"] not in record
    if first:
        record[lm["id"]] = {"by": person.id, "turn": world.turn, "metres": round(metres(world, person.pos)),
                            "pos": list(lm["pos"])}
    world.emit("summit", person.id, {"landmark": lm["id"], "metres": round(metres(world, person.pos)),
                                     "first": first, "pos": list(lm["pos"])})


def sight_bonus(world: "World", pos) -> int:
    return max(0, min(SIGHT_MAX, int((metres(world, pos) - SIGHT_FROM_M) // SIGHT_STEP_M) + 1)) \
        if metres(world, pos) >= SIGHT_FROM_M else 0


def warm(world: "World", person) -> bool:
    if world.spec.get("arcana"):                       # A1: ember, the fire within
        from civsim.world import arcana
        if arcana.kindled(world, person):
            return True
    if world.spec.get("designs"):                      # K1: something made to keep warm
        from civsim.world import designs
        if designs.strength(world, person, "warms") >= 1:
            return True
    for item, n in person.inventory.items():
        if n and WARM_PROPERTY in world.properties_of(item):
            return True
    return False


def tick(world: "World") -> None:
    """The cold of high places."""
    if world.turn % COLD_EVERY:
        return
    from civsim.world.rooms import sheltered
    for pid in list(world.living_ids()):
        p = world.people[pid]
        if temperature(world, p.pos) >= FREEZING or warm(world, p) or sheltered(world, p) is not None:
            continue
        p.energy = max(0, p.energy - 1)
        if p.health > 1:
            p.health -= 1
        world.emit("freezing", pid, {"health": p.health, "metres": round(metres(world, p.pos)), "pos": list(p.pos)})
