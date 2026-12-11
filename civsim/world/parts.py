"""Parts: a material in a simple shape, placed in a tile's slots (M17).

People don't build "a hut" here; they shape carried material into parts and place them. What the
placed parts *do* is derived from them later (M18); this module owns the parts themselves.
Parts live alongside fixed buildings and are off unless a world has a "parts" section:

    "parts": {
      "shapes": {"log": {"from": {"wood": 2}, "fits": ["ground", "edge", "top"]}, ...},
      "top_needs_edges": 2
    }

- A shape is made from any one material in "from" (that many units) and fits the slot kinds in "fits".
  A shape that fits nothing (cord) is carried and used, not placed.
- A carried part is an inventory item named "<material>_<shape>", e.g. "stone_block".
- Slots on a tile: "ground", "top", and one "edge_<dir>" per grid direction. A "top" needs
  `top_needs_edges` edge parts under it to rest on, and an edge holding up a top can't be taken.
- Parts go on walkable, open ground (no building), on your tile or one next to it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from civsim.world.world import World

Pos = tuple[int, int]
SLOT_KINDS = ("ground", "edge", "top", "floor", "wall", "centre", "roof")   # the last four: build grid (M29)


@dataclass(frozen=True)
class Shape:
    name: str
    sources: tuple[tuple[str, int], ...]     # (material, units) options
    fits: tuple[str, ...]
    requires_known: tuple[str, ...] = ()     # tech: ideas a maker must know (a kiln needs pottery)

    def units(self, material: str) -> int | None:
        return dict(self.sources).get(material)


@dataclass
class Part:
    id: str
    material: str
    shape: str
    pos: Pos
    slot: str
    owner_id: str | None
    placed_turn: int
    hp: int = 0
    burning: bool = False
    wet_until: int = -1
    support: float | None = None     # build-grid worlds (M29): structural support, 0-1

    @property
    def item(self) -> str:
        return f"{self.material}_{self.shape}"

    def to_dict(self) -> dict:
        d = {"id": self.id, "material": self.material, "shape": self.shape, "pos": list(self.pos),
             "slot": self.slot, "owner_id": self.owner_id, "placed_turn": self.placed_turn,
             "hp": self.hp, "burning": self.burning}
        if self.support is not None:
            d["support"] = self.support
        return d


def load_shapes(spec: dict | None) -> dict[str, Shape]:
    out = {}
    for name, cfg in ((spec or {}).get("shapes") or {}).items():
        if "_" in name:
            raise ValueError(f"shape {name}: names can't contain '_' (part items are <material>_<shape>)")
        src = tuple(sorted((str(m), int(n)) for m, n in cfg.get("from", {}).items()))
        if not src or any(n <= 0 for _, n in src):
            raise ValueError(f"shape {name}: needs at least one material with a positive amount")
        fits = tuple(cfg.get("fits", ()))
        bad = [f for f in fits if f not in SLOT_KINDS]
        if bad:
            raise ValueError(f"shape {name}: unknown slot kinds {bad}")
        out[name] = Shape(name, src, fits, tuple(cfg.get("requires_known", ())))
    return out


def part_items(world: "World") -> dict[str, tuple[str, str]]:
    """Every part item name -> (material, shape)."""
    return {f"{m}_{s.name}": (m, s.name) for s in world.shapes.values() for m, _ in s.sources}


def slots(world: "World") -> list[str]:
    from civsim.world import build
    if build.enabled(world):
        return build.slots(world)
    return ["ground", *(f"edge_{d}" for d in world.grid.dirs), "top"]


def slot_kind(slot: str) -> str:
    return slot.split("@", 1)[0].split("_", 1)[0]


def _slot(world: "World", params: dict):
    """The slot a place/take means. In build-grid worlds "wall_e" with level 1 is "wall_e@1"."""
    from civsim.world import build
    slot = params.get("slot")
    if isinstance(slot, str) and build.enabled(world) and "@" not in slot:
        lv = params.get("level", 0)
        slot = f"{slot}@{lv}" if isinstance(lv, int) and not isinstance(lv, bool) else slot
    return slot


def parts_at(world: "World", pos: Pos) -> dict[str, Part]:
    return {slot: world.placed[(pos, slot)] for slot in slots(world) if (pos, slot) in world.placed}


def edges_at(world: "World", pos: Pos) -> int:
    return sum(1 for d in world.grid.dirs if (pos, f"edge_{d}") in world.placed)


def top_needs(world: "World") -> int:
    return int((world.spec.get("parts") or {}).get("top_needs_edges", 2))


def target(world: "World", person, where) -> tuple[Pos | None, str | None]:
    """The tile a place/take acts on: your own (where omitted or "here") or the one in direction `where`."""
    if where in (None, "", "here"):
        return person.pos, None
    if where not in world.grid.dirs:
        return None, f"where must be 'here' or one of {', '.join(world.grid.dirs)}"
    pos = world.grid.step(person.pos, where)
    if not world.in_bounds(pos):
        return None, "that is the edge of the world"
    return pos, None


def strength(world: "World", material: str) -> int:
    m = world.materials.get(material)
    return m.strength if m else 5


# ---------------------------------------------------------------- validation and effects

def shape_error(world: "World", person, params: dict) -> str | None:
    if not world.shapes:
        return "parts can't be made in this world"
    name, material = params.get("shape"), params.get("material")
    if not isinstance(name, str) or name not in world.shapes:
        return f"unknown shape '{name}' (shapes: {', '.join(sorted(world.shapes))})"
    s = world.shapes[name]
    lacking = [d for d in getattr(s, "requires_known", ()) if d not in person.known_recipes]
    if lacking:
        return f"a {name} needs knowledge of {', '.join(x.replace('_', ' ') for x in lacking)}"
    n = s.units(material) if isinstance(material, str) else None
    if n is None:
        return f"a {name} is made from {' or '.join(m for m, _ in s.sources)}"
    if person.count(material) < n:
        return f"a {material} {name} takes {n} {material}; you have {person.count(material)}"
    return None


def apply_shape(world: "World", person, params: dict) -> None:
    s, material = world.shapes[params["shape"]], params["material"]
    person.remove(material, s.units(material))
    item = f"{material}_{s.name}"
    person.add(item, 1)
    world.emit("shaped", person.id, {"item": item, "material": material, "shape": s.name})


def place_error(world: "World", person, params: dict) -> str | None:
    if not world.shapes:
        return "parts can't be placed in this world"
    from civsim.world import build
    item, slot = params.get("part"), _slot(world, params)
    items = part_items(world)
    if not isinstance(item, str) or item not in items:
        return f"'{item}' is not a part (make one with shape)"
    if person.count(item) < 1:
        return f"you aren't carrying a {item.replace('_', ' ')}"
    if build.enabled(world):
        material, shape = items[item]
        if not isinstance(slot, str):
            return "slot must be like floor, wall_e, centre or roof (with a level)"
        pos, err = target(world, person, params.get("where"))
        return err or build.place_error(world, pos, slot, material, world.shapes[shape])
    if not isinstance(slot, str) or slot not in slots(world):
        return f"slot must be one of {', '.join(slots(world))}"
    material, shape = items[item]
    if slot_kind(slot) not in world.shapes[shape].fits:
        fits = world.shapes[shape].fits
        return f"a {shape} goes in {' or '.join(fits)} slots" if fits else f"a {shape} isn't placed; it's used"
    pos, err = target(world, person, params.get("where"))
    if err:
        return err
    tile = world.tiles[pos]
    if not world.walkable(pos):
        return f"you can't place parts on {tile.terrain}"
    if tile.building_id is not None:
        return f"a {world.buildings[tile.building_id].type} already stands there"
    if (pos, slot) in world.placed:
        return f"there is already a {world.placed[(pos, slot)].item.replace('_', ' ')} in the {slot} slot"
    if slot == "top" and edges_at(world, pos) < top_needs(world):
        return f"a top needs {top_needs(world)} edge parts under it to rest on"
    return None


def apply_place(world: "World", person, params: dict) -> None:
    from civsim.world import build
    item, slot = params["part"], _slot(world, params)
    material, shape = part_items(world)[item]
    pos, _ = target(world, person, params.get("where"))
    if build.enabled(world):
        pos, slot = build.canonical(world, pos, slot)
    person.remove(item, 1)
    p = Part(id=world.next_id("x"), material=material, shape=shape, pos=pos, slot=slot,
             owner_id=person.id, placed_turn=world.turn, hp=strength(world, material))
    world.placed[(pos, slot)] = p
    if build.enabled(world):
        from civsim.world import rooms
        build.recompute(world)
        rooms.on_placed(world, p)
    world.emit("placed", person.id, {"part_id": p.id, "item": item, "material": material, "shape": shape,
                                     "slot": slot, "pos": list(pos)})


def take_error(world: "World", person, params: dict) -> str | None:
    if not world.shapes:
        return "there are no parts in this world"
    from civsim.world import build
    slot = _slot(world, params)
    if not isinstance(slot, str) or slot not in slots(world):
        return f"slot must be one of {', '.join(slots(world)[:12])}..." if build.enabled(world) else \
            f"slot must be one of {', '.join(slots(world))}"
    pos, err = target(world, person, params.get("where"))
    if err:
        return err
    if build.enabled(world):
        pos, slot = build.canonical(world, pos, slot)
        if (pos, slot) not in world.placed:
            return "nothing is in that slot there"
        return "your hands are full" if person.space() < 1 else None
    if (pos, slot) not in world.placed:
        return f"nothing is in the {slot} slot there"
    if slot_kind(slot) == "edge" and (pos, "top") in world.placed and edges_at(world, pos) <= top_needs(world):
        return "the top rests on it; take the top first"
    if person.space() < 1:
        return "your hands are full"
    return None


def apply_take(world: "World", person, params: dict) -> None:
    from civsim.world import build
    pos, _ = target(world, person, params.get("where"))
    slot = _slot(world, params)
    if build.enabled(world):
        pos, slot = build.canonical(world, pos, slot)
    p = world.placed.pop((pos, slot))
    person.add(p.item, 1)
    world.emit("took", person.id, {"part_id": p.id, "item": p.item, "slot": p.slot, "pos": list(pos),
                                   "owner": p.owner_id})
    if build.enabled(world):
        from civsim.world import rooms
        rooms.on_removed(world, p)
        build.settle(world, by=person.id)          # what it held up may fall
