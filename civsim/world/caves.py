"""T7 of docs/terrain-plan.md: caves, a world below (geo worlds; a "caves" section in the world file).

- **Where:** a few cave systems per world (sparse: finding one matters). Each starts at a mouth on a hillside
  and winds under the land as "worms" with branches; some have a second mouth. Made once with the world.
- **Going down:** at a mouth, `descend` takes you underground (depth 1) and `ascend` brings you back. Below, you
  move only through cave cells.
- **Dark:** you see 1 cell around you underground, 3 with a torch (wood and fiber; one burns out every
  TORCH_TURNS turns underground). You see only people below with you; animals and weather can't reach you.
- **Shelter:** a cave is out of the cold: no freezing, no winter-night bite.
- **What's down there:** stone everywhere; tin, ochre and crystal that the surface doesn't have; still pools with
  blind fish; and wonders (a crystal cavern, a glowworm grotto, a great chamber) that are landmarks seen only below.
- **Painting:** with ochre, `paint` leaves a mark on the cave wall (a few words) that stays; people who come
  later see it.

Nothing here touches world.rng after generation.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

TORCH_TURNS = 12
DARK_SIGHT, TORCH_SIGHT = 1, 3
CAVE_RESOURCES = {
    "tin": {"regen_every": 0, "properties": ["metal", "heavy"]},
    "ochre": {"regen_every": 0, "properties": ["pigment", "moldable"]},
    "crystal": {"regen_every": 0, "properties": ["glassy", "hard"]},
}
TORCH = {"torch": {"kind": "item", "cost": {"wood": 1, "fiber": 1}, "makes": 2,
                   "description": "Light underground: see 3 cells instead of 1. One burns out every 12 turns below.",
                   "discover": {"after": {"descended": 1}}}}
HILLS = ("hills", "copper hills", "peaks", "alpine meadow", "glacier")


@dataclass
class CaveCell:
    """Tile-like: gathering works on it the way it works on a surface tile."""
    pos: tuple
    resources: dict = field(default_factory=dict)
    max_resources: dict = field(default_factory=dict)
    regen_every: dict = field(default_factory=dict)
    depth: int = 1


# ---------------------------------------------------------------- making them (with the world)

def generate(seed: int, rows: list[str], terrain_names: dict, width: int, height: int, grid, heights) -> dict:
    """{"cells": {"x,y": {resource: n}}, "entrances": [[x, y], ...], "systems": [...], "wonders": [...]}."""
    rng = random.Random(seed * 1009 + 77)
    name = lambda p: terrain_names.get(rows[p[1]][p[0]], "")                  # noqa: E731
    solid = lambda p: 0 <= p[0] < width and 0 <= p[1] < height and name(p) not in (    # noqa: E731
        "ocean", "open sea", "lake", "river", "waterfall")
    land = sum(1 for y in range(height) for x in range(width) if solid((x, y)))
    n_systems = max(2, min(6, land // 4000))
    mouths = []
    candidates = []
    for y in range(2, height - 2):
        for x in range(2, width - 2):
            p = (x, y)
            if name(p) not in HILLS:
                continue
            low = [q for q in grid.neighbors(p) if solid(q) and name(q) not in HILLS and name(q) not in ("glacier",)
                   and heights(p) - heights(q) > 60]
            if low:
                candidates.append(p)
    rng.shuffle(candidates)
    for p in candidates:
        if all(grid.distance(p, q) > 25 for q in mouths):
            mouths.append(p)
        if len(mouths) == n_systems:
            break
    cells: dict = {}
    systems, entrances, wonders = [], [], []
    dirs = list(grid.dirs)
    for k, mouth in enumerate(mouths):
        mine = {mouth}
        worms = [(mouth, rng.randrange(len(dirs)), rng.randint(40, 90))]
        while worms:
            at, d, length = worms.pop()
            for _ in range(length):
                r = rng.random()
                d = (d + (1 if r < 0.15 else -1 if r < 0.3 else 0)) % len(dirs)
                nxt = grid.step(at, dirs[d])
                if not solid(nxt) or min(nxt[0], nxt[1], width - 1 - nxt[0], height - 1 - nxt[1]) < 2:
                    d = rng.randrange(len(dirs))
                    continue
                at = nxt
                mine.add(at)
                if rng.random() < 0.05 and len(worms) < 4:
                    worms.append((at, rng.randrange(len(dirs)), rng.randint(10, 30)))
        ends = [mouth]
        far = max(sorted(mine), key=lambda p: grid.distance(p, mouth))
        if name(far) in HILLS and grid.distance(far, mouth) > 10 and rng.random() < 0.6:
            ends.append(far)
        for p in sorted(mine):
            res = {"stone": 2}
            r = rng.random()
            if r < 0.12:
                res["tin"] = rng.randint(2, 4)
            elif r < 0.2:
                res["ochre"] = 2
            elif r < 0.24:
                res["crystal"] = rng.randint(1, 2)
            elif r < 0.27:
                res["fish"] = 1                                        # a still pool, with blind fish
            cells[f"{p[0]},{p[1]}"] = res
        entrances += [list(e) for e in ends]
        systems.append({"id": f"cave{k + 1}", "mouths": [list(e) for e in ends], "size": len(mine)})
        inner = sorted(mine, key=lambda p: (-grid.distance(p, mouth), p))
        crystals = [p for p in sorted(mine) if "crystal" in cells[f"{p[0]},{p[1]}"]]
        if crystals and len(crystals) >= 2:
            wonders.append({"kind": "crystal cavern", "pos": list(crystals[0]), "size": len(crystals), "wonder": 0.85})
        elif len(mine) > 70:
            wonders.append({"kind": "great chamber", "pos": list(inner[len(inner) // 3]), "size": len(mine), "wonder": 0.8})
        elif k % 2 == 0:
            wonders.append({"kind": "glowworm grotto", "pos": list(inner[0]), "size": 1, "wonder": 0.75})
    for w in wonders:
        w["underground"] = True
    return {"cells": cells, "entrances": entrances, "systems": systems, "wonders": wonders}


# ---------------------------------------------------------------- the rules

def enabled(world: "World") -> bool:
    return bool(world.spec.get("caves"))


def cells(world: "World") -> dict:
    c = world.__dict__.get("_cave_cells")
    if c is None:
        c = {}
        for key, res in world.spec["caves"]["cells"].items():
            x, y = (int(v) for v in key.split(","))
            c[(x, y)] = CaveCell((x, y), dict(res), {k: v for k, v in res.items()})
        world.__dict__["_cave_cells"] = c
    return c


def entrances(world: "World") -> set:
    e = world.__dict__.get("_cave_mouths")
    if e is None:
        e = world.__dict__["_cave_mouths"] = {tuple(p) for p in world.spec["caves"]["entrances"]}
    return e


def depth(person) -> int:
    return person.__dict__.get("depth", 0)


def underground(person) -> bool:
    return depth(person) > 0


def sight(person, world=None) -> int:
    if person.count("torch") > 0:
        return TORCH_SIGHT
    if world is not None and world.spec.get("arcana"):            # A1: tin, keen senses in the dark
        from civsim.world import arcana
        if arcana.keen_below(world, person):
            return TORCH_SIGHT
    if world is not None and world.spec.get("designs"):          # K1: a lamp someone made
        from civsim.world import designs
        s = designs.strength(world, person, "lights")
        if s:
            return min(TORCH_SIGHT + 1, DARK_SIGHT + 1 + s)
    return DARK_SIGHT


def validate_descend(world, person, params) -> str | None:
    if not enabled(world) or tuple(person.pos) not in entrances(world):
        return "there's no cave mouth here"
    if underground(person):
        return "you're already underground"
    return None


def apply_descend(world, person, params) -> None:
    person.__dict__["depth"] = 1
    person.__dict__["below_since"] = world.turn
    world.emit("descended", person.id, {"pos": list(person.pos)})


def validate_ascend(world, person, params) -> str | None:
    if not underground(person):
        return "you're not underground"
    if tuple(person.pos) not in entrances(world):
        return "there's no way up here; find a cave mouth"
    return None


def apply_ascend(world, person, params) -> None:
    person.__dict__["depth"] = 0
    world.emit("ascended", person.id, {"pos": list(person.pos)})


def move_error(world, person, target) -> str | None:
    if tuple(target) not in cells(world):
        return "solid rock that way"
    return None


def validate_paint(world, person, params) -> str | None:
    if not underground(person):
        return "paintings are made on cave walls"
    if person.count("ochre") < 1:
        return "you need ochre to paint"
    msg = params.get("message")
    if not isinstance(msg, str) or not msg.strip() or len(msg) > 80:
        return "say what you paint, in up to 80 characters"
    if tuple(person.pos) in paintings(world):
        return "this wall is already painted"
    return None


def apply_paint(world, person, params) -> None:
    from civsim.world import landmarks
    person.remove("ochre", 1)
    p = {"by": person.id, "band": landmarks.band(world, person.id), "turn": world.turn,
         "message": params["message"].strip(), "pos": list(person.pos)}
    paintings(world)[tuple(person.pos)] = p
    world.emit("painted", person.id, dict(p))


def paintings(world) -> dict:
    return world.__dict__.setdefault("paintings", {})


def gather_cell(world, person, resource):
    c = cells(world).get(tuple(person.pos))
    return c if c is not None and c.resources.get(resource, 0) > 0 else None


def view(world, person) -> list[dict]:
    """What a person underground sees: the cave cells within their (torch) light."""
    out = []
    cs, mouths, art = cells(world), entrances(world), paintings(world)
    for p in world.grid.within(person.pos, sight(person, world), world.width, world.height):
        c = cs.get(tuple(p))
        if c is None:
            continue
        d = {"pos": list(p), "terrain": "cave", "resources": {k: v for k, v in sorted(c.resources.items()) if v > 0},
             "walkable": True, "buildable": False, "underground": True}
        if tuple(p) in mouths:
            d["cave_mouth"] = True
        if tuple(p) in art:
            d["painting"] = {k: art[tuple(p)][k] for k in ("message", "by", "turn")}
        out.append(d)
    return out


def tick(world: "World") -> None:
    """Torches burn down; people who see a painting for the first time notice it."""
    art = paintings(world)
    for pid in world.living_ids():
        p = world.people[pid]
        if not underground(p):
            continue
        below = world.turn - p.__dict__.get("below_since", world.turn)
        if below and below % TORCH_TURNS == 0 and p.count("torch") > 0:
            p.remove("torch", 1)
            world.emit("torch_burned_out", pid, {"left": p.count("torch")})
        seen = p.__dict__.setdefault("paintings_seen", set())
        for pos, painting in art.items():
            if pos not in seen and painting["by"] != pid and world.distance(p.pos, pos) <= sight(p, world):
                seen.add(pos)
                world.emit("saw_painting", pid, {"message": painting["message"], "by": painting["by"],
                                                 "pos": list(pos)})
