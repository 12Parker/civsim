"""Rules the world's state must keep after every turn (dev tool; `runner --check`, `soak --check`).

0 A.D. and OpenTTD fill their simulations with asserts; this is ours, kept outside the rules so it costs nothing
unless asked for. A broken invariant means some rule corrupted the state quietly: checking each turn turns that into
a failure at the turn it happened, not hundreds of turns later as an odd hash or a crash in the viewer.

    problems = check(world)            # [] when all is well
    assert_ok(world)                   # raises InvariantError naming the turn and every problem

Checks read the world only; they never draw from `world.rng` or change state, so a checked run plays out exactly as
an unchecked one.
"""
from __future__ import annotations

from collections import Counter

from civsim.body.person import MAX_ENERGY


class InvariantError(AssertionError):
    pass


def check(world) -> list[str]:
    bad: list[str] = []
    body = world.body
    living = set(world.living_ids())
    for pid, p in world.people.items():
        if p.alive != (pid in living):
            bad.append(f"{pid}: alive={p.alive} but living list says {pid in living}")
        if not p.alive:
            continue
        if not world.in_bounds(tuple(p.pos)):
            bad.append(f"{pid} out of bounds at {tuple(p.pos)}")
        for item, n in p.inventory.items():
            if not isinstance(n, int) or n < 0:
                bad.append(f"{pid} carries {n!r} {item}")
        if not 0 <= p.energy <= MAX_ENERGY:
            bad.append(f"{pid} energy {p.energy} outside 0..{MAX_ENERGY}")
        if not 0 <= p.satiety <= body.max_satiety:
            bad.append(f"{pid} satiety {p.satiety} outside 0..{body.max_satiety}")
        if not 0 < p.health <= body.max_health:
            bad.append(f"{pid} health {p.health} outside 1..{body.max_health} while alive")
        for parent in p.parents:
            if parent not in world.people:
                bad.append(f"{pid} has unknown parent {parent}")
    on_tile = Counter()
    for bid, b in world.buildings.items():
        if b.id != bid:
            bad.append(f"building {bid} calls itself {b.id}")
        if not world.in_bounds(tuple(b.pos)):
            bad.append(f"building {bid} out of bounds at {tuple(b.pos)}")
        if b.owner_id and b.owner_id not in world.people and not getattr(b, "old", False):
            bad.append(f"building {bid} owned by unknown {b.owner_id}")
        on_tile[tuple(b.pos)] += 1
    for pos in _tiles_held(world):
        t = world.tiles.view(pos) if hasattr(world.tiles, "view") else world.tiles[pos]
        for r, n in t.resources.items():
            if n < 0:
                bad.append(f"tile {pos} has {n} {r}")
        if t.building_id is not None and t.building_id not in world.buildings:
            bad.append(f"tile {pos} points at missing building {t.building_id}")
    for aid, a in world.animals.items():
        if getattr(a, "alive", True) and not world.in_bounds(tuple(a.pos)):
            bad.append(f"animal {aid} out of bounds at {tuple(a.pos)}")
    for oid, o in world.offers.items():
        for side in ("from_id", "to_id"):
            who = getattr(o, side, None)
            if who is not None and who not in world.people:
                bad.append(f"offer {oid} {side} unknown {who}")
    return bad


def _tiles_held(world):
    """Tiles that exist as objects: all of them, or only awake chunks' on lazy worlds (W5)."""
    if getattr(world, "_lazy", False):
        return list(world.tiles.changed())
    return world.tile_order


def assert_ok(world) -> None:
    bad = check(world)
    if bad:
        more = f" (+{len(bad) - 20} more)" if len(bad) > 20 else ""
        raise InvariantError(f"turn {world.turn}: " + "; ".join(bad[:20]) + more)
