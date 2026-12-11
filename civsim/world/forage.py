"""Foraging by the hour from an area (an idea from the night of the day plan; worlds with real days, `day.forage`).

`forage {resource, hours}` gathers from the land around rather than one tile: each turn it takes from the richest
tile within FORAGE_RANGE (as much as a gather would), without walking from tile to tile. A day's foraging is one
decision and the land around a camp visibly thins. It practises foraging (or the resource's own skill).
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

FORAGE_RANGE = 2


def enabled(world: "World") -> bool:
    return bool((world.spec.get("day") or {}).get("forage"))


def best_tile(world: "World", person, res: str):
    """The tile within reach with the most of it (nearest, then lowest position, on ties)."""
    best, key = None, None
    for pos in world.grid.within(person.pos, FORAGE_RANGE, world.width, world.height):
        if not world.walkable(pos):
            continue
        t = world.tiles[pos]
        n = t.resources.get(res, 0)
        k = (-n, world.distance(pos, person.pos), pos)
        if n > 0 and (key is None or k < key):
            best, key = t, k
    return best


def validate(world: "World", person, params) -> str | None:
    if not enabled(world):
        return "there's no foraging over an area in this world (gather)"
    res = params.get("resource")
    if not isinstance(res, str) or res not in world.resource_types:
        return f"unknown resource '{res}'"
    rt = world.resource_types[res]
    if rt.gather_from == "adjacent":
        return f"{res} is taken from beside it: gather"
    if rt.requires_tool and person.count(rt.requires_tool) == 0 and not any(
            res in it.enables and person.count(n) > 0 for n, it in world.items.items()):
        return f"you need a {rt.requires_tool} to gather {res}"
    if person.__dict__.get("depth", 0):
        return "not underground"
    if person.space() <= 0:
        return "inventory full"
    if best_tile(world, person, res) is None:
        return f"no {res} within {FORAGE_RANGE} tiles"
    return None


def apply(world: "World", person, params) -> None:
    res = params["resource"]
    t = best_tile(world, person, res)
    n = min(world.gather_amount(person, res), t.resources.get(res, 0), person.space())
    if n <= 0:
        return
    t.resources[res] -= n
    person.add(res, n)
    world.emit("gathered", person.id, {"resource": res, "amount": n, "tile": list(t.pos), "forage": True})
