"""The build grid (M29): pieces in cells stacked up to `levels` storeys, held up by structural integrity.

A world opts in with "levels" in its "parts" section; M17 worlds (no "levels") keep their single-level slots.

    "parts": {"levels": 4, "shapes": {...}, "support": {"wood": {"up": 0.1, "side": 0.2}, ...}}

Slots, per tile and level L:
- floor@L    what you stand on (floor@0 is on the ground; floor@1 is the floor of the storey above)
- wall_<d>@L a wall on one of the tile's edges. An edge is shared with the neighbouring tile, so walls are
             stored once, under the tile that sorts first (`canonical`)
- centre@L   a post, stairs, hearth, bed or chest in the middle of the tile
- roof@L     a roof resting on the walls (or a post) of level L

Structural integrity, after Valheim but deterministic:
- a piece on the ground has support 1.0;
- otherwise its support is the best of (a supporter's support - this piece's loss), where the loss depends on
  the piece's material and whether the support comes from below ("up") or from beside ("side");
- below MIN_SUPPORT a piece can't be placed, and an existing one falls: it becomes rubble on its tile
  (half its material, gatherable again) and a `collapsed` event that people see and remember.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

OPPOSITE = {"e": "w", "w": "e", "ne": "sw", "sw": "ne", "nw": "se", "se": "nw", "n": "s", "s": "n"}
GRID_KINDS = ("floor", "wall", "centre", "roof")
POSTS = {"post", "stairs"}          # centre pieces that carry weight up to the next level
MIN_SUPPORT = 0.1
DEFAULT_LOSS = {"up": 0.15, "side": 0.4}
GROUND = "ground"


def enabled(world: "World") -> bool:
    return bool((world.spec.get("parts") or {}).get("levels"))


def levels(world: "World") -> int:
    return int((world.spec.get("parts") or {}).get("levels", 1))


def slots(world: "World") -> list[str]:
    names = ["floor", *(f"wall_{d}" for d in world.grid.dirs), "centre", "roof"]
    return [f"{n}@{lv}" for lv in range(levels(world)) for n in names]


def split(slot: str) -> tuple[str, int]:
    name, _, lv = slot.partition("@")
    return name, int(lv) if lv.isdigit() else -1


def kind(slot: str) -> str:
    return split(slot)[0].split("_")[0]


def canonical(world: "World", pos, slot: str):
    """Walls live under the tile that sorts first, so both sides of an edge name the same wall."""
    name, lv = split(slot)
    if name.startswith("wall_"):
        d = name[5:]
        n = world.grid.step(pos, d)
        if world.in_bounds(n) and n < pos:
            return n, f"wall_{OPPOSITE[d]}@{lv}"
    return pos, slot


def _loss(world: "World", material: str, how: str) -> float:
    table = (world.spec.get("parts") or {}).get("support", {})
    return float(table.get(material, DEFAULT_LOSS)[how])


def _walls_around(world: "World", pos, lv: int) -> list:
    return [canonical(world, pos, f"wall_{d}@{lv}") for d in world.grid.dirs]


def supporters(world: "World", pos, slot: str) -> list[tuple]:
    """(supporting piece key or GROUND, "up" | "side") for a (canonical) slot."""
    name, lv = split(slot)
    k = name.split("_")[0]
    placed = world.placed
    out: list[tuple] = []

    def post_at(p, level):
        part = placed.get((p, f"centre@{level}"))
        return part is not None and part.shape in POSTS

    if k == "wall":
        n = world.grid.step(pos, name[5:])
        if lv == 0:
            return [(GROUND, "up")] if world.walkable(pos) or (world.in_bounds(n) and world.walkable(n)) else []
        out.append((canonical(world, pos, f"wall_{name[5:]}@{lv - 1}"), "up"))
        for t in (pos, n):
            if world.in_bounds(t):
                out.append(((t, f"floor@{lv}"), "up"))
                if post_at(t, lv - 1):
                    out.append(((t, f"centre@{lv - 1}"), "up"))
    elif k == "floor":
        if lv == 0:
            return [(GROUND, "up")] if world.walkable(pos) else []
        out += [(w, "up") for w in _walls_around(world, pos, lv - 1)]
        if post_at(pos, lv - 1):
            out.append(((pos, f"centre@{lv - 1}"), "up"))
        out += [((n, f"floor@{lv}"), "side") for n in world.neighbor_cache[pos]]
    elif k == "centre":
        if lv == 0:
            return [(GROUND, "up")] if world.walkable(pos) else []
        out.append(((pos, f"floor@{lv}"), "up"))
        if post_at(pos, lv - 1):
            out.append(((pos, f"centre@{lv - 1}"), "up"))
    elif k == "roof":
        out += [(w, "up") for w in _walls_around(world, pos, lv)]
        if post_at(pos, lv):
            out.append(((pos, f"centre@{lv}"), "up"))
        out += [((n, f"roof@{lv}"), "side") for n in world.neighbor_cache[pos]]
    return [(key, how) for key, how in out if key == GROUND or key in placed]


def support_of(world: "World", pos, slot: str, material: str, values: dict | None = None) -> float:
    best = 0.0
    for key, how in supporters(world, pos, slot):
        if key == GROUND:
            return 1.0
        have = values.get(key, 0.0) if values is not None else (world.placed[key].support or 0.0)
        best = max(best, have - _loss(world, material, how))
    return round(best, 4)


def recompute(world: "World") -> list:
    """Support for every piece, relaxed until stable; returns the keys that can no longer stand."""
    keys = sorted(world.placed)
    values = {k: 0.0 for k in keys}
    for _ in range(len(keys) + 1):
        changed = False
        for key in keys:
            part = world.placed[key]
            v = support_of(world, key[0], key[1], part.material, values)
            if v > values[key] + 1e-9:
                values[key], changed = v, True
        if not changed:
            break
    for key in keys:
        world.placed[key].support = values[key]
    return [k for k in keys if values[k] < MIN_SUPPORT]


def settle(world: "World", by: str | None = None) -> list:
    """Recompute support; pieces that can't stand fall as rubble. Returns the fallen parts."""
    fallen = recompute(world)
    if not fallen:
        return []
    from civsim.world import rooms
    parts = []
    for key in fallen:
        part = world.placed.pop(key)
        rooms.on_removed(world, part)
        parts.append(part)
        units = _units(world, part)
        if part.material in world.resource_types and units:
            tile = world.tiles[part.pos]
            tile.resources[part.material] = tile.resources.get(part.material, 0) + units
    recompute(world)
    by_tile: dict = {}
    for p in parts:
        by_tile.setdefault(p.pos, []).append(p)
    for pos, ps in sorted(by_tile.items()):
        near = [pid for pid in world.living_ids() if world.distance(world.people[pid].pos, pos) <= 3]
        owners = sorted({p.owner_id for p in ps if p.owner_id})
        world.emit("collapsed", by, {"pos": list(pos), "pieces": [f"{p.material} {p.shape}" for p in ps],
                                     "owners": owners}, sorted(set(near) | set(o for o in owners if o in world.people)))
    return parts


def _units(world: "World", part) -> int:
    shape = world.shapes.get(part.shape)
    n = shape.units(part.material) if shape else 0
    return max(1, (n or 0) // 2)


HINTS = {
    "wall": "a wall above the ground needs a wall below it, a floor under it or a post beside it",
    "floor": "an upper floor needs walls or a post below it, or a floor next to it",
    "centre": "it needs a floor under it",
    "roof": "a roof needs walls or a post on its level, or a roof next to it",
}


def place_error(world: "World", pos, slot: str, material: str, shape) -> str | None:
    name, lv = split(slot)
    if lv < 0 or slot not in slots(world):
        return f"slot must be like floor@0, wall_e@1, centre@0 or roof@1 (levels 0-{levels(world) - 1})"
    k = kind(slot)
    if k not in shape.fits:
        return f"a {shape.name} goes in {' or '.join(shape.fits)} slots" if shape.fits else f"a {shape.name} isn't placed; it's used"
    tile = world.tiles[pos]
    if tile.building_id is not None:
        return f"a {world.buildings[tile.building_id].type} already stands there"
    if k != "wall" and not world.walkable(pos):
        return f"you can't build on {tile.terrain}"
    cpos, cslot = canonical(world, pos, slot)
    if (cpos, cslot) in world.placed:
        p = world.placed[(cpos, cslot)]
        return f"there is already a {p.material} {p.shape} there"
    if k == "roof" and (pos, f"floor@{lv + 1}") in world.placed:
        return "there is a floor above; a roof goes on top"
    v = support_of(world, cpos, cslot, material)
    if v < MIN_SUPPORT:
        return f"it wouldn't hold: {HINTS[k]}"
    return None


LEVEL_WORDS = ["ground level", "first storey", "second storey", "third storey"]


def describe_slot(world: "World", slot: str) -> str:
    """"wall_e@1" -> "east wall, first storey"."""
    name, lv = split(slot)
    where = LEVEL_WORDS[lv] if 0 <= lv < len(LEVEL_WORDS) else f"level {lv}"
    if name.startswith("wall_"):
        return f"{world.grid.dir_names.get(name[5:], name[5:])} wall, {where}"
    return f"{name}, {where}"


def decay(world: "World") -> list:
    """Walls left standing with no roof fall down (spec `parts.decay_days`, default off): at each dawn, a ground
    wall on an edge where neither tile has a roof, a centre piece or a building falls as rubble (half its material
    back on the tile, a `collapsed` event) once nobody has placed a piece on or beside either tile for
    `decay_days`. A house someone is still working on keeps its walls. Returns the fallen parts."""
    days = int((world.spec.get("parts") or {}).get("decay_days") or 0)
    if not days or world.turn % world.day_length:
        return []
    since = world.turn - days * world.day_length

    def housed(pos) -> bool:
        if world.tiles[pos].building_id:
            return True
        return any((pos, f"{k}@{lv}") in world.placed for lv in range(levels(world)) for k in ("roof", "centre"))

    recent = {p.pos for p in world.placed.values() if p.placed_turn > since}
    near_recent = set()
    for q in recent:
        near_recent.add(q)
        near_recent.update(world.neighbors(q))
    old = []
    for key in sorted(world.placed, key=lambda k: (k[0], k[1])):
        pos, slot = key
        if not slot.startswith("wall_") or not slot.endswith("@0") or pos in near_recent:
            continue
        other = world.grid.step(pos, slot[5:].split("@")[0])
        inside = world.in_bounds(other)
        if housed(pos) or (inside and (housed(other) or other in near_recent)):
            continue
        old.append(key)
    if not old:
        return []
    from civsim.world import rooms
    parts = []
    for key in old:
        part = world.placed.pop(key)
        rooms.on_removed(world, part)
        parts.append(part)
        units = _units(world, part)
        if part.material in world.resource_types and units:
            tile = world.tiles[part.pos]
            tile.resources[part.material] = tile.resources.get(part.material, 0) + units
    for p in parts:
        world.emit("collapsed", None, {"pos": list(p.pos), "pieces": [f"{p.material} {p.shape}"],
                                       "owners": [p.owner_id] if p.owner_id else [], "why": "left unroofed"},
                   [p.owner_id] if p.owner_id in world.people else [])
    settle(world)                                    # anything that leaned on them falls too
    return parts
