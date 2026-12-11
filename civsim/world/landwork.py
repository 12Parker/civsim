"""K5 of docs/creation-plan.md: people change the land (geo --create worlds).

`shape_land {work, dir}` works on the tile next to you in `dir` (pave works on your own tile):
- dig: a channel; ground next to water becomes river (water reaches new places; fish follow);
- pond: grass, scrub or meadow becomes a lake;
- clear: forest, old forest or taiga becomes grass, and you get 3 wood;
- plant: grass or scrub becomes forest (it costs 2 wood, or 2 berries for a grove);
- dam: a river tile becomes a still pool (a lake) behind your dam;
- pave: your tile becomes road for good (2 stone).

Each costs 2 energy. The world records every change (`landwork`: position -> what it became, who, when), keeps
it in snapshots and replays, and the 3D view redraws the land where it changed.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

WATER = ("river", "lake", "ocean", "open sea", "ford", "waterfall")
WORKS = {
    "dig": {"from": ("grass", "scrub", "beach", "alpine meadow", "tundra", "desert", "marsh"), "to": "r", "near_water": True},
    "pond": {"from": ("grass", "scrub", "alpine meadow", "tundra"), "to": "l"},
    "clear": {"from": ("forest", "old forest", "taiga"), "to": "G", "gives": {"wood": 3}},
    "plant": {"from": ("grass", "scrub"), "to": "F", "costs": ({"wood": 2}, {"berries": 2})},
    "dam": {"from": ("river",), "to": "l"},
    "pave": {"from": ("grass", "scrub", "beach", "tundra", "desert"), "to": None, "costs": ({"stone": 2},), "own": True},
}
ENERGY = 2


def enabled(world: "World") -> bool:
    return bool(world.spec.get("designs")) and bool(world.spec.get("geo"))


def record(world: "World") -> dict:
    return world.__dict__.setdefault("landwork", {})


def _target(world, person, params):
    work = params.get("work")
    if WORKS.get(work, {}).get("own"):
        return tuple(person.pos)
    d = params.get("dir")
    if d not in world.grid.dirs:
        return None
    return world.grid.step(tuple(person.pos), d)


def validate(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "this world can't be reshaped"
    work = params.get("work")
    if work not in WORKS:
        return f"work must be one of {', '.join(WORKS)}"
    rule = WORKS[work]
    pos = _target(world, person, params)
    if pos is None or not world.in_bounds(pos):
        return "say which way (dir)"
    if person.energy < ENERGY:
        return "too tired to work the land"
    here = world.terrain_at(pos).name
    if here not in rule["from"]:
        return f"you can't {work} {here}"
    if world.tiles[pos].building_id is not None and work != "pave":
        return "something is built there"
    if rule.get("near_water") and not any(world.terrain_at(n).name in WATER for n in world.neighbors(pos)):
        return "a channel has to start from water"
    costs = rule.get("costs")
    if costs and not any(person.has_all(c) for c in costs):
        return "you need " + " or ".join(", ".join(f"{v} {k}" for k, v in c.items()) for c in costs)
    if work == "pave":
        from civsim.world import works
        if works.is_road(world, pos):
            return "it's already a road"
    return None


def apply(world: "World", person, params) -> None:
    work = params["work"]
    rule = WORKS[work]
    pos = _target(world, person, params)
    person.energy = max(0, person.energy - ENERGY)
    for c in rule.get("costs") or ():
        if person.has_all(c):
            person.remove_all(c)
            break
    for k, v in (rule.get("gives") or {}).items():
        person.add(k, min(v, person.space()))
    before = world.terrain_at(pos).name
    if rule["to"] is None:                                  # pave: a road for good
        from civsim.world import works
        works.roads(world)[pos] = max(works.roads(world).get(pos, 0), works.ROAD_STEPS * 4)
        after = "road"
    else:
        change(world, pos, rule["to"])
        after = world.terrain_at(pos).name
    record(world)[f"{pos[0]},{pos[1]}"] = {"work": work, "was": before, "now": after, "by": person.id, "turn": world.turn,
                                           "sym": rule["to"]}
    world.emit("land_changed", person.id, {"work": work, "pos": list(pos), "was": before, "now": after})


def change(world: "World", pos, sym: str) -> None:
    """Make the tile at pos this terrain, keeping the world's views of it in step."""
    x, y = pos
    t = world.terrain_types[sym]
    if world._lazy:
        rows = world.tiles.rows
        rows[y] = rows[y][:x] + sym + rows[y][x + 1:]
    tile = world.tiles[pos]
    tile.terrain = t.name
    tile.max_resources = dict(t.resources)
    tile.resources = {k: min(v, tile.resources.get(k, v)) for k, v in t.resources.items()}
    world._ticking = None
    if hasattr(world, "neighbor_cache"):
        pass                                                # neighbours don't change, only what's on them
