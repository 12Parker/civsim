"""Rooms, and what being indoors does (M30). Function is derived from the pieces placed, never declared.

A room is a set of cells (tile, storey) that are each floored (the ground, or a floor piece) and covered (a
roof, or the floor of the storey above), joined through edges with no wall, and closed on every outside edge
by a wall or a door. More than MAX_CELLS cells isn't a room; it's a hall open to the weather in practice.

What a room gives:
- shelter: no rain or wind inside;
- warmth: the insulation of its walls and cover (materials table), +1 for a hearth that can breathe,
  -0.1 per door;
- smoke: a hearth in a room with no door fills it with smoke (comfort lost, coughing, lungs suffer);
- comfort (the rest bonus, like a hut's): 1 for shelter, +1 for a bed, +1 for a hearth that isn't smoky.

The climate (a "climate" section; off unless present):
- "cold": winter nights hurt people who aren't sheltered (a room, a hut, or standing by an open fire), down
  to 1 health but no further: cold weakens, and hunger or wolves finish the job;
- "soak": rain soaks people outside for a few turns; being wet on a winter night doubles the cold's bite.
  (A first version also made soaked people rest worse; with frequent rain that halved populations, so
  wetness now only matters in the cold.)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from civsim.world import build

if TYPE_CHECKING:
    from civsim.world.world import World

MAX_CELLS = 12
CLIMATE_DEFAULTS = {"cold": {"seasons": ["winter"], "night_from": 0.6, "every": 6, "damage": 1},
                    "soak": {"turns": 4}}


@dataclass
class Room:
    id: int
    level: int
    cells: list = field(default_factory=list)
    insulation: float = 1.0
    doors: int = 0
    hearth: bool = False
    beds: int = 0
    chests: int = 0

    @property
    def smoky(self) -> bool:
        return self.hearth and self.doors == 0

    @property
    def warmth(self) -> float:
        return round(self.insulation + (1.0 if self.hearth and not self.smoky else 0.0) - 0.1 * self.doors, 2)

    @property
    def comfort(self) -> int:
        return 1 + (1 if self.beds else 0) + (1 if self.hearth and not self.smoky else 0)

    def to_dict(self) -> dict:
        return {"id": self.id, "level": self.level, "cells": [list(c) for c in self.cells], "warmth": self.warmth,
                "comfort": self.comfort, "smoky": self.smoky, "doors": self.doors, "hearth": self.hearth,
                "beds": self.beds, "chests": self.chests}


def _insulation(world: "World", material: str) -> float:
    m = world.materials.get(material)
    return m.insulation if m else 1.0


def find(world: "World") -> dict:
    """{(pos, level): Room} for every cell inside a room. Cached until a piece changes."""
    version = getattr(world, "build_version", 0)
    cached = getattr(world, "_rooms", None)
    if cached is not None and cached[0] == version:
        return cached[1]
    placed, by_cell, rooms = world.placed, {}, 0
    for lv in range(build.levels(world)):
        def floored(t):
            return (lv == 0 and world.walkable(t)) or (t, f"floor@{lv}") in placed

        def covered(t):
            return (t, f"roof@{lv}") in placed or (t, f"floor@{lv + 1}") in placed
        candidates = sorted({k[0] for k in placed if (k[1].startswith(("roof@", "floor@")))})
        seen = set()
        for start in candidates:
            if start in seen or not (floored(start) and covered(start)):
                continue
            cells, edges, ok, queue = [], [], True, [start]
            seen.add(start)
            while queue:
                t = queue.pop()
                cells.append(t)
                for d in world.grid.dirs:
                    key = build.canonical(world, t, f"wall_{d}@{lv}")
                    if key in placed:
                        edges.append(placed[key])
                        continue
                    n = world.grid.step(t, d)
                    if not world.in_bounds(n) or not (floored(n) and covered(n)):
                        ok = False                       # an open edge to the outside
                        continue
                    if n not in seen:
                        seen.add(n)
                        queue.append(n)
            if not ok or len(cells) > MAX_CELLS:
                continue
            cells.sort()
            covers = [placed.get((t, f"roof@{lv}")) or placed.get((t, f"floor@{lv + 1}")) for t in cells]
            shell = edges + covers
            rooms += 1
            room = Room(id=rooms, level=lv, cells=[(t, lv) for t in cells],
                        insulation=round(sum(_insulation(world, p.material) for p in shell) / len(shell), 2),
                        doors=sum(1 for p in edges if p.shape == "door"))
            for t in cells:
                c = placed.get((t, f"centre@{lv}"))
                if c is not None:
                    room.hearth |= c.shape == "hearth"
                    room.beds += c.shape == "bed"
                    room.chests += c.shape == "chest"
            for t in cells:
                by_cell[(t, lv)] = room
    world._rooms = (version, by_cell)
    return by_cell


def room_at(world: "World", pos, level: int = 0):
    if not build.enabled(world) or not world.placed:
        return None
    return find(world).get((tuple(pos), level))


def sheltered(world: "World", person) -> str | None:
    """Why a person is out of the weather: "room", "hut", "fire" or "cave"; None if they aren't."""
    if person.__dict__.get("depth", 0):                  # T7
        return "cave"
    if room_at(world, person.pos) is not None:
        return "room"
    if world.buildings_near(person.pos, "rest_bonus"):
        return "hut"
    if world.buildings_near(person.pos, "cook_bonus"):
        return "fire"
    return None


def climate(world: "World") -> dict | None:
    cfg = world.spec.get("climate")
    if cfg is None:
        return None
    return {k: {**CLIMATE_DEFAULTS[k], **v} for k, v in cfg.items() if k in CLIMATE_DEFAULTS}


def tick(world: "World") -> None:
    """Winter nights hurt the unsheltered; rain soaks people outside. No randomness."""
    rules = climate(world)
    if not rules:
        return
    from civsim.world.ecology import season
    if "soak" in rules and world.weather is not None and world.weather.raining:
        for pid in world.living_ids():
            p = world.people[pid]
            if sheltered(world, p) is None:
                if getattr(p, "wet_until", -1) < world.turn:
                    world.emit("soaked", pid, {"pos": list(p.pos)})
                p.wet_until = world.turn + rules["soak"]["turns"]
    cold = rules.get("cold")
    if cold and season(world)[0] in cold["seasons"]:
        phase = (world.turn % world.day_length) / world.day_length
        if phase >= cold["night_from"] and world.turn % cold["every"] == 0:
            for pid in list(world.living_ids()):
                p = world.people[pid]
                if sheltered(world, p) is None:
                    wet = getattr(p, "wet_until", -1) >= world.turn
                    if p.health <= 1:
                        continue                         # gentle: cold weakens but doesn't kill on its own
                    p.health = max(1, p.health - cold["damage"] * (2 if wet else 1))
                    world.emit("cold", pid, {"health": p.health, "pos": list(p.pos), "wet": wet})


def on_removed(world: "World", part) -> None:
    """A piece left the world (taken, collapsed, burned): undo what it gave its owner."""
    world.build_version = getattr(world, "build_version", 0) + 1
    if part.shape == "chest" and part.owner_id in world.people:
        world.people[part.owner_id].capacity -= CHEST_CAPACITY


def on_placed(world: "World", part) -> None:
    world.build_version = getattr(world, "build_version", 0) + 1
    if part.shape == "chest" and part.owner_id in world.people:
        world.people[part.owner_id].capacity += CHEST_CAPACITY


CHEST_CAPACITY = 5
